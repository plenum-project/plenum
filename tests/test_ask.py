"""Ask (0.46.0, docs/ask.md): an agent that reads the data foundation.

The guard is tested against a real ClickHouse (PLENUM_TEST_CLICKHOUSE_URL),
each way in: what the store's read-only mode refuses by itself, and what
only the check of the text refuses. The agent and the page are tested with
a scripted model.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace
from urllib.parse import urlparse

import anyio
import pytest

from plenum.agent import AgentConfig, AskAgent, Conversations
from plenum.ops import activity as act
from plenum.ops import ask
from plenum.publish import clickhouse, design
from plenum.publish.clickhouse import StoreError
from plenum.web import build_app, required_role
from tests.conftest import TEST_URL, signed_in

CLICKHOUSE_URL = os.environ.get("PLENUM_TEST_CLICKHOUSE_URL")
needs_store = pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
OTHER_DB = "plenum_ask_other"


# --- the check of the text (no store needed) -----------------------------------

REFUSED_BY_TEXT = [
    ("INSERT INTO point VALUES (1)", "begins with SELECT"),
    ("ALTER TABLE point DELETE WHERE 1", "begins with SELECT"),
    ("DROP TABLE point", "begins with SELECT"),
    ("TRUNCATE TABLE point", "begins with SELECT"),
    ("CREATE TABLE x (a UInt8) ENGINE = Memory", "begins with SELECT"),
    ("KILL QUERY WHERE 1", "begins with SELECT"),
    ("SET max_execution_time = 0", "begins with SELECT"),
    ("SYSTEM FLUSH LOGS", "begins with SELECT"),
    ("SHOW DATABASES", "begins with SELECT"),
    ("SELECT 1; SELECT 2", "one statement"),
    ("SELECT 1; DROP TABLE point", "one statement"),
    ("SELECT 1 SETTINGS max_execution_time = 0", "SETTINGS"),
    ("SELECT 1 FORMAT JSON", "FORMAT"),
    ("SELECT 1 INTO OUTFILE 'x.csv'", "OUTFILE"),
    ("SELECT * FROM url('http://example.com/x.csv', CSV, 'a String')", "url()"),
    ("SELECT * FROM URL ('http://example.com/x.csv', CSV, 'a String')", "URL()"),
    ("SELECT * FROM remote('localhost', system.one)", "remote()"),
    ("SELECT * FROM remoteSecure('localhost', db.t)", "remoteSecure()"),
    ("SELECT * FROM cluster('default', system.one)", "cluster()"),
    ("SELECT * FROM file('/etc/passwd', LineAsString)", "file()"),
    ("SELECT file('x.txt')", "file()"),
    ("SELECT * FROM s3('http://h/x.csv')", "s3()"),
    ("SELECT * FROM mysql('h:3306', 'd', 't', 'u', 'p')", "mysql()"),
    ("SELECT * FROM postgresql('h:5432', 'd', 't', 'u', 'p')", "postgresql()"),
    ("SELECT * FROM executable('x.sh', CSV, 'a String')", "executable()"),
    ("SELECT * FROM jdbc('x', 'y')", "jdbc()"),
    ("SELECT * FROM odbc('x', 'y')", "odbc()"),
    ("SELECT * FROM hdfs('hdfs://h/x', CSV)", "hdfs()"),
    ("SELECT * FROM input('a String')", "input()"),
    ("SELECT * FROM merge('system', '.*')", "merge()"),
    ("SELECT dictGet('d', 'v', 1)", "dictGet()"),
    ("SELECT joinGet('t', 'v', 1)", "joinGet()"),
    ("SELECT aiGenerate('hello')", "aiGenerate()"),
    ("SELECT * FROM system.tables", "another database"),
    ("SELECT * FROM System.Tables", "another database"),
    ('SELECT * FROM "system"."users"', "another database"),
    ("SELECT * FROM `system` . `users`", "another database"),
    ("SELECT * FROM system/* hidden */.users", "another database"),
    ("SELECT * FROM information_schema.tables", "another database"),
    ("SELECT * FROM INFORMATION_SCHEMA.TABLES", "another database"),
    ("SELECT * FROM default.t", "another database"),
    (f"SELECT * FROM {OTHER_DB}.secret", "another database"),
    ("SELECT 1 # comment", "#"),
    ("SELECT $$text$$", "$"),
    ("SELECT 'not closed", "not closed"),
    ("SELECT 1 /* not closed", "not closed"),
    ("", "empty"),
]


@pytest.mark.parametrize("sql,why", REFUSED_BY_TEXT)
def test_the_text_check_refuses(sql, why):
    with pytest.raises(ask.Refused) as e:
        ask.check_sql(sql, "plenum", ["plenum", OTHER_DB, "system", "default"])
    assert why.lower() in str(e.value).lower()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM point",
        "select count() from plenum.point_data where ts > now() - interval 1 day",
        "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
        "(SELECT 1)",
        "DESCRIBE TABLE point",
        "SELECT 'url(x) and system.users; DROP' AS words",  # in a string: only words
        "SELECT p.point_name FROM point AS p -- a comment; with a semicolon\n",
        "SELECT 1;",
        "SELECT toStartOfHour(ts) AS hour, avg(val_num) FROM point_data GROUP BY hour",
        "SELECT formatDateTime(now(), '%F')",
        "SELECT number FROM numbers(10)",
    ],
)
def test_the_text_check_lets_a_read_through(sql):
    out = ask.check_sql(sql, "plenum", ["plenum", "system", "default"])
    assert not out.endswith(";")


def test_limits_come_from_the_environment_within_bounds():
    assert ask.limits({}) == ask.Limits(30, 1000, 100_000_000)
    got = ask.limits({"PLENUM_ASK_MAX_SECONDS": "60", "PLENUM_ASK_MAX_ROWS": "5000"})
    assert (got.max_seconds, got.max_rows) == (60, 5000)
    # out of bounds, or not a whole number: the default stands
    got = ask.limits({"PLENUM_ASK_MAX_SECONDS": "100000", "PLENUM_ASK_MAX_ROWS": "-1"})
    assert (got.max_seconds, got.max_rows) == (30, 1000)


def test_the_model_is_shown_what_fits_and_told_the_rest():
    r = ask.QueryResult(columns=["n", "text"], types=["UInt64", "String"])
    r.rows = [[i, "x" * 100] for i in range(1000)]
    r.row_count = 1000
    text = ask.for_model(r, chars=5000)
    body = json.loads(text)
    assert len(text) <= 5000 and 0 < len(body["rows"]) < 1000
    assert "the person sees all of them" in body["shown_to_you"]
    small = json.loads(ask.for_model(ask.QueryResult(columns=["a"], rows=[[1]], row_count=1)))
    assert small["rows"] == [[1]] and "shown_to_you" not in small


# --- conversations -------------------------------------------------------------


def test_a_conversation_is_its_owners_and_is_dropped_when_idle(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr("plenum.agent.time.monotonic", lambda: clock[0])
    convs = Conversations(idle_s=3600, cap=3)
    a = convs.take(None, "alice")
    assert convs.take(a.id, "alice") is a
    # someone else with the id gets a new one; alice's stays hers
    b = convs.take(a.id, "bob")
    assert b is not a and b.owner == "bob" and convs.take(a.id, "alice") is a
    # an hour without use and it is gone
    clock[0] += 3601
    assert convs.take(a.id, "alice") is not a
    # no more than the cap: the least recently used goes
    convs = Conversations(cap=2)
    one = convs.take(None, "x")
    clock[0] += 1
    two = convs.take(None, "x")
    clock[0] += 1
    convs.take(None, "x")
    assert len(convs) == 2 and two.id in convs._by_id and one.id not in convs._by_id


# --- a real store ----------------------------------------------------------------


def _connect():
    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/") or "plenum_test"
    return clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username or "default", u.password or "", database
    )


@pytest.fixture
def store():
    s = _connect()
    db = s.database
    s.client.command(f"CREATE DATABASE IF NOT EXISTS `{db}`")
    s.client.command(f"DROP TABLE IF EXISTS `{db}`.ask_probe")
    s.client.command(
        f"CREATE TABLE `{db}`.ask_probe (n UInt32, label String) ENGINE = MergeTree ORDER BY n "
        "COMMENT 'A probe for the Ask tests.'"
    )
    s.client.command(
        f"INSERT INTO `{db}`.ask_probe SELECT number, toString(number) FROM numbers(5)"
    )
    s.client.command(f"CREATE DATABASE IF NOT EXISTS {OTHER_DB}")
    s.client.command(f"DROP TABLE IF EXISTS {OTHER_DB}.secret")
    s.client.command(f"CREATE TABLE {OTHER_DB}.secret (s String) ENGINE = Memory")
    s.client.command(f"INSERT INTO {OTHER_DB}.secret VALUES ('not yours')")
    yield s
    s.client.command(f"DROP TABLE IF EXISTS `{db}`.ask_probe")
    s.client.command(f"DROP DATABASE IF EXISTS {OTHER_DB}")
    s.close()


def _probe_rows(s) -> int:
    return s.client.command(f"SELECT count() FROM `{s.database}`.ask_probe")


def _store_only(s, sql, seconds=30, rows=1000, read=100_000_000):
    """The store's own refusal, with the text check out of the way."""
    return s.read_only(sql, seconds, rows, read)


@needs_store
@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO ask_probe VALUES (9, 'x')",
        "ALTER TABLE ask_probe DELETE WHERE 1",
        "ALTER TABLE ask_probe ADD COLUMN y UInt8",
        "DROP TABLE ask_probe",
        "TRUNCATE TABLE ask_probe",
        "CREATE TABLE ask_made (a UInt8) ENGINE = Memory",
        "SET max_execution_time = 0",
        "SELECT 1 SETTINGS max_execution_time = 0",
        "SELECT 1 SETTINGS max_result_rows = 0",
        "SELECT 1 SETTINGS readonly = 0",
        "SELECT * FROM url('http://192.0.2.1/x.csv', CSV, 'a String')",
        "SELECT * FROM remote('localhost', system.one)",
        "SELECT * FROM s3('http://192.0.2.1/x.csv', CSV, 'a String')",
        "SELECT * FROM mysql('192.0.2.1:3306', 'd', 't', 'u', 'p')",
        "SELECT * FROM postgresql('192.0.2.1:5432', 'd', 't', 'u', 'p')",
        "SELECT * FROM executable('x.sh', CSV, 'a String')",
        "SYSTEM FLUSH LOGS",
        "OPTIMIZE TABLE ask_probe",
    ],
)
def test_the_store_itself_refuses_writes_and_settings(store, sql):
    """readonly: 1 alone stops each of these, even with the text check out of
    the way: the store login Plenum uses can write, and here it cannot."""
    with pytest.raises(StoreError) as e:
        _store_only(store, sql)
    assert "readonly" in str(e.value).lower()
    assert _probe_rows(store) == 5
    assert store.client.command(f"EXISTS TABLE `{store.database}`.ask_made") in (0, "0")


@needs_store
@pytest.mark.parametrize(
    "sql",
    [
        "KILL QUERY WHERE query_id = 'none'",
        "SELECT name FROM system.users",
        f"SELECT s FROM {OTHER_DB}.secret",
        "SELECT * FROM cluster('default', system.one)",
        "SHOW GRANTS",
    ],
)
def test_what_read_only_mode_lets_through_the_text_check_refuses(store, db, monkeypatch, sql):
    """These run under readonly: 1 (another database, the store's users, a
    cluster's tables, stopping someone else's query). Ask refuses them before
    they are sent."""
    _store_only(store, sql)  # the store alone runs it
    monkeypatch.setattr(ask.core, "open_store", lambda conn, actor=None: _connect())
    r = ask.run_query(db, sql)
    assert r.refused and not r.rows and r.problems[0].startswith("refused:")


@needs_store
def test_a_read_comes_back_with_names_types_and_rows(store, db, monkeypatch):
    monkeypatch.setattr(ask.core, "open_store", lambda conn, actor=None: _connect())
    r = ask.run_query(
        db,
        "SELECT n, label, toDateTime64('2026-01-02 03:04:05', 3, 'UTC') AS t "
        "FROM ask_probe ORDER BY n",
    )
    assert r.ok and r.columns == ["n", "label", "t"] and r.types[0] == "UInt32"
    assert r.rows[0] == [0, "0", "2026-01-02T03:04:05+00:00"] and r.row_count == 5
    assert not r.truncated and r.rows_read == 5
    # the limits went with the query, and are what the query sees
    r = ask.run_query(
        db,
        "SELECT getSetting('readonly'), getSetting('max_execution_time'), "
        "getSetting('max_rows_to_read')",
    )
    assert r.rows == [[1, 30, 100_000_000]]


@needs_store
def test_rows_past_the_limit_are_left_out_and_said(store, db, monkeypatch):
    monkeypatch.setattr(ask.core, "open_store", lambda conn, actor=None: _connect())
    r = ask.run_query(db, "SELECT number FROM numbers(5000)")
    assert r.ok and r.row_count == 1000 and r.truncated
    r = ask.run_query(db, "SELECT number FROM numbers(1000)")
    assert r.row_count == 1000 and not r.truncated
    r = ask.run_query(db, "SELECT number FROM numbers(50)", lim=ask.Limits(max_rows=10))
    assert r.row_count == 10 and r.truncated


@needs_store
def test_a_slow_or_huge_query_is_stopped(store, db, monkeypatch):
    monkeypatch.setattr(ask.core, "open_store", lambda conn, actor=None: _connect())
    r = ask.run_query(db, "SELECT sleep(3)", lim=ask.Limits(max_seconds=1))
    assert not r.ok and "stopped after 1 seconds" in r.problems[0]
    r = ask.run_query(
        db,
        "SELECT count() FROM numbers(100000000000) WHERE sipHash64(number) = 0",
        lim=ask.Limits(max_seconds=1, max_rows_to_read=10**12),
    )
    assert not r.ok and "stopped after 1 seconds" in r.problems[0]
    r = ask.run_query(db, "SELECT count() FROM numbers(200000000)")
    assert not r.ok and "more than 100,000,000 rows" in r.problems[0]


@needs_store
def test_the_tables_are_read_from_the_store_and_working_tables_left_out(store, db, monkeypatch):
    for t in (design.POINT, design.HISTORY_MAP):
        store.client.command(f"DROP TABLE IF EXISTS `{store.database}`.`{t.name}`")
        store.client.command(clickhouse.create_sql(store.database, t))
    monkeypatch.setattr(ask.core, "open_store", lambda conn, actor=None: _connect())
    r = ask.store_tables(db)
    names = {t.name: t for t in r.tables}
    assert r.source == "store" and "point" in names and "ask_probe" in names
    assert "history_map" not in names  # "Not for reading"
    point = names["point"]
    assert point.description == design.POINT.description
    assert point.columns[0].name == "point_id" and point.columns[0].description == ""
    only = ask.store_tables(db, ["point", "nothing_here"])
    assert [t.name for t in only.tables] == ["point"] and "nothing_here" in only.notes[0]
    full = only.tables[0]
    assert full.columns[0].description == design.POINT.columns[0].description
    text = ask.tables_text(only)
    assert "  - point_id UUID: " in text and len(ask.tables_text(r)) < ask.MODEL_CHARS
    for t in (design.POINT, design.HISTORY_MAP):
        store.client.command(f"DROP TABLE IF EXISTS `{store.database}`.`{t.name}`")


class _NoSystem:
    """A store whose account may not read system tables."""

    database = "plenum"

    def query(self, sql, parameters=None, given=None):
        raise StoreError("Not enough privileges")

    def close(self):
        pass


def test_without_the_store_s_own_list_plenum_s_design_is_given(db):
    r = ask.store_tables(db, store=_NoSystem())
    names = {t.name for t in r.tables}
    assert r.source == "design" and "point_data" in names and "serves" in names
    assert "history_landing" not in names and "history_map" not in names
    assert "would not list its own tables" in r.notes[0]


def test_with_no_store_set_up_it_says_so(db):
    r = ask.run_query(db, "SELECT 1")
    assert not r.ok and "not set up" in r.problems[0]
    assert "not set up" in ask.store_tables(db).problems[0]


# --- the agent -------------------------------------------------------------------


class FakeModel:
    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append(kw)
        blocks, stop = self.turns.pop(0)
        return SimpleNamespace(
            content=[SimpleNamespace(model_dump=lambda b=b: b) for b in blocks], stop_reason=stop
        )


def _cfg():
    return AgentConfig(provider="anthropic", model="fake", configured=True)


def _tool(name, args, i="t1"):
    return {"type": "tool_use", "id": i, "name": name, "input": args}


def _events(agent, text):
    from plenum.agent import Conversation

    out = []

    async def go():
        async for ev in agent.turn(Conversation(id="c"), text):
            out.append(ev)

    anyio.run(go)
    return out


def test_ask_offers_two_tools_and_runs_no_other(db):
    model = FakeModel(
        [
            (
                [
                    _tool("tree", {}, "a"),
                    _tool("use_tool", {"name": "load_locations", "arguments": {}}, "b"),
                    _tool("find_tool", {"query": "load"}, "c"),
                    _tool("set_wiki", {"building": "x", "text": "y", "commit": True}, "d"),
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "I can only read the store."}], "end_turn"),
        ]
    )
    agent = AskAgent(client=model, cfg=_cfg(), database_url=TEST_URL)
    ev = _events(agent, "build me a building")
    assert [t["name"] for t in model.calls[0]["tools"]] == ["list_store_tables", "query_store"]
    assert model.calls[0]["system"].startswith("You answer questions about buildings")
    results = [e for e in ev if e["type"] == "tool_result"]
    assert [r["name"] for r in results] == ["tree", "load_locations", "find_tool", "set_wiki"]
    assert not any(r["ok"] for r in results if r["name"] != "find_tool")
    assert "refused: Ask has two tools" in results[0]["preview"]
    assert agent.server is None  # it has no way to reach the other tools at all


def test_a_query_reaches_the_page_in_full_and_the_model_in_part(db, monkeypatch):
    rows = [[i, f"room {i}"] for i in range(800)]
    fake = ask.QueryResult(
        sql="SELECT 1", columns=["n", "room"], types=["UInt32", "String"], rows=rows, row_count=800
    )
    monkeypatch.setattr(ask, "run_query", lambda conn, sql: fake)
    model = FakeModel(
        [
            (
                [
                    _tool("query_store", {"sql": "SELECT n, room FROM room"}),
                    _tool("find_tool", {"query": "x"}, "t2"),
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "800 rooms."}], "end_turn"),
        ]
    )
    agent = AskAgent(client=model, cfg=_cfg(), database_url=TEST_URL)
    ev = _events(agent, "how many rooms?")
    res, found = [e for e in ev if e["type"] == "tool_result"]
    assert "rows" not in found  # one tool's rows never ride on the next one's event
    assert res["ok"] and len(res["rows"]) == 800 and res["columns"] == ["n", "room"]
    assert res["query"] == "SELECT 1"
    back = [
        m
        for m in model.calls[1]["messages"]
        if m["role"] == "user" and m["content"] != "how many rooms?"
    ]
    sent = back[-1]["content"][0]["content"]
    assert back[-1]["content"][0]["type"] == "tool_result"
    assert len(sent) <= ask.MODEL_CHARS


# --- the page's routes -------------------------------------------------------------


def test_every_signed_in_user_may_ask_and_nothing_else_is_opened():
    assert required_role("POST", "/api/ask/chat") == "viewer"
    assert required_role("GET", "/api/ask/status") == "viewer"
    assert required_role("POST", "/api/ask/chat/x") == "operator"
    assert required_role("POST", "/api/agent/chat") == "operator"


def test_a_viewer_asks_and_activity_keeps_the_question_and_the_query(db, monkeypatch):
    monkeypatch.setattr(
        ask,
        "run_query",
        lambda conn, sql: (
            ask.record(conn, "query", sql),
            ask.QueryResult(sql=sql, columns=["n"], rows=[[3]], row_count=1),
        )[1],
    )
    model = FakeModel(
        [
            ([_tool("query_store", {"sql": "SELECT count() AS n FROM building"})], "tool_use"),
            ([{"type": "text", "text": "There are **3** buildings."}], "end_turn"),
        ]
    )
    agent = AskAgent(client=model, cfg=_cfg(), database_url=TEST_URL)
    c = signed_in(build_app(TEST_URL, ask_agent=agent), role="viewer", username="vera")
    status = c.get("/api/ask/status").json()
    assert status["model"]["configured"] and not status["store"]["configured"]
    assert status["samples"] and status["limits"]["max_rows"] == 1000
    r = c.post("/api/ask/chat", json={"message": "How many buildings?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
    assert events[0]["type"] == "conversation"
    res = next(e for e in events if e["type"] == "tool_result")
    assert res["rows"] == [[3]] and res["query"].startswith("SELECT count()")
    assert events[-1]["type"] == "done"
    page = act.activity(db, area="Ask")
    said = [line.text for e in page.entries for line in e.lines]
    assert "asked: How many buildings?" in said
    assert "ran a query: SELECT count() AS n FROM building" in said
    assert {e.who for e in page.entries} == {"vera"}
    assert {e.via for e in page.entries} == {act.VIA["agent"]}
    assert "Ask" in act.areas(admin=False)


def test_one_person_cannot_continue_another_s_conversation(db):
    model = FakeModel([([{"type": "text", "text": "one"}], "end_turn")] * 3)
    agent = AskAgent(client=model, cfg=_cfg(), database_url=TEST_URL)
    app = build_app(TEST_URL, ask_agent=agent)
    a = signed_in(app, role="viewer", username="ann")
    b = signed_in(app, role="viewer", username="ben")

    def conv(client, cid=None):
        r = client.post("/api/ask/chat", json={"message": "hi", "conversation_id": cid})
        return json.loads(r.text.splitlines()[0][6:])["id"]

    first = conv(a)
    assert conv(a, first) == first
    assert conv(b, first) != first


def test_with_no_model_the_page_is_told_plainly(db, monkeypatch):
    for k in ("PLENUM_LLM_MODEL", "ANTHROPIC_API_KEY", "PLENUM_LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("plenum.settings.read_secrets", lambda path=None: {})
    c = signed_in(build_app(TEST_URL), role="viewer")
    assert c.get("/api/ask/status").json()["model"]["configured"] is False
    r = c.post("/api/ask/chat", json={"message": "hi"})
    assert r.status_code == 400 and "no model is connected" in r.json()["detail"]


def test_the_help_names_only_controls_the_page_has():
    import re
    from pathlib import Path

    from plenum import ops

    page = (Path(__file__).resolve().parents[1] / "ui/src/pages/Ask.tsx").read_text()
    doc = ops.help("ask")
    assert doc.title == "Ask"
    for name in set(re.findall(r"\*\*([^*]+)\*\*", doc.text)):
        assert name in page, f"the help names {name}, which the page does not have"
    assert f"{ask.MAX_ROWS:,} rows" in doc.text and f"{ask.MAX_SECONDS} seconds" in doc.text


def test_ask_over_the_chat_completions_api(db, monkeypatch):
    """The same two tools, and the same refusal, through a provider reached
    over chat completions (`ChatClient`)."""
    from tests.test_chat_api import StandIn, say

    monkeypatch.setattr(
        ask,
        "run_query",
        lambda conn, sql: ask.QueryResult(sql=sql, columns=["n"], rows=[[9]], row_count=1),
    )
    model = StandIn(
        [
            say(calls=[("c1", "query_store", {"sql": "SELECT 9 AS n"}), ("c2", "tree", {})]),
            say("Nine."),
        ]
    )
    cfg = AgentConfig(
        provider="compatible", model="m", base_url="https://models.example/v1", configured=True
    )
    agent = AskAgent(client=model.client(), cfg=cfg, database_url=TEST_URL)
    ev = _events(agent, "how many?")
    sent = model.requests[0]["body"]
    assert [t["function"]["name"] for t in sent["tools"]] == ["list_store_tables", "query_store"]
    assert sent["messages"][0]["role"] == "system"
    res = [e for e in ev if e["type"] == "tool_result"]
    assert res[0]["ok"] and res[0]["rows"] == [[9]]
    assert not res[1]["ok"] and "refused" in res[1]["preview"]
    assert ev[-2] == {"type": "text", "text": "Nine."}
