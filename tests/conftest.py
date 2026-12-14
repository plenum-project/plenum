"""Test fixtures.

Database tests need a Postgres reachable via PLENUM_TEST_DATABASE_URL and are
skipped otherwise. Each test gets the `plenum` schema dropped and migrated
fresh, so point this at a throwaway database.
"""

from __future__ import annotations

import os

import pytest

from plenum.db import connect, migrate

TEST_URL = os.environ.get("PLENUM_TEST_DATABASE_URL")
# the web app starts the MQTT listener by itself (0.31.1): not in an app a test
# builds, where it would outlive the test. tests/test_mqtt.py starts its own.
os.environ.setdefault("PLENUM_MQTT", "off")
# the same for the Haystack reader (0.34.0); tests/test_haystack.py starts its own
os.environ.setdefault("PLENUM_HAYSTACK", "off")


def _fresh_connection():
    if not TEST_URL:
        pytest.skip("PLENUM_TEST_DATABASE_URL not set")
    conn = connect(TEST_URL)
    with conn.cursor() as cur:
        cur.execute("drop schema if exists plenum cascade")
    conn.commit()
    migrate(conn)
    with conn.cursor() as cur:
        cur.execute("set search_path = plenum, public")
        # the historian's tables are outside the schema dropped above: without
        # this, one test's samples are another test's stale device
        cur.execute("select to_regclass('volttron.data') is not null")
        if cur.fetchone()[0]:
            cur.execute("truncate volttron.data, volttron.topics restart identity")
    conn.commit()
    return conn


@pytest.fixture
def db():
    """A freshly migrated schema per test."""
    conn = _fresh_connection()
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def db_module():
    """A freshly migrated schema shared by one test module (for slow setup)."""
    conn = _fresh_connection()
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def ontology_db(db_module):
    """A migrated schema with the full Brick release loaded (needs brickschema)."""
    pytest.importorskip("brickschema")
    from plenum.brick.load import load_ontology

    stats = load_ontology(db_module)
    assert stats.classes > 1700
    return db_module


TEST_PASSWORD = "test password 1234"


def signed_in(app, role: str = "admin", username: str | None = None):
    """A TestClient for `app`, signed in as a fresh user with `role`.
    Every /api route needs a session (0.5.6)."""
    from fastapi.testclient import TestClient

    from plenum.ops import users

    username = username or f"test-{role}"
    conn = connect(TEST_URL)
    try:
        users.add_user(conn, username, TEST_PASSWORD, role, actor="test")
    finally:
        conn.close()
    client = TestClient(app)
    r = client.post("/api/auth/login", json={"username": username, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    return client
