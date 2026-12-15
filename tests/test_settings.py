"""Settings from the screen: an app-owned secrets file, env wins, no echo."""

import os
import stat

from plenum import settings
from plenum.agent import agent_config
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in


def test_write_read_and_mode(tmp_path):
    p = tmp_path / "s.env"
    settings.write_secrets({"PLENUM_LLM_MODEL": "m", "AWS_SECRET_ACCESS_KEY": "s3cr3t", "X": ""}, p)
    assert settings.read_secrets(p) == {"PLENUM_LLM_MODEL": "m", "AWS_SECRET_ACCESS_KEY": "s3cr3t"}
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_update_env_wins_and_describe_hides_secrets(tmp_path, monkeypatch):
    p = tmp_path / "s.env"
    monkeypatch.setenv("PLENUM_SECRETS_FILE", str(p))
    for k in (
        "PLENUM_LLM_PROVIDER",
        "PLENUM_LLM_MODEL",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PLENUM_LLM_PROVIDER", "bedrock")  # the server's choice
    fields = settings.update(
        {
            "PLENUM_LLM_PROVIDER": "anthropic",  # ignored: server wins
            "PLENUM_LLM_MODEL": "us.anthropic.x",
            "AWS_ACCESS_KEY_ID": "AKIA123",
            "AWS_SECRET_ACCESS_KEY": "very-secret",
        }
    )
    by = {f["key"]: f for f in fields}
    assert by["PLENUM_LLM_PROVIDER"] == {
        "key": "PLENUM_LLM_PROVIDER",
        "secret": False,
        "source": "server",
        "value": "bedrock",
        "length": 0,
    }
    assert (
        by["PLENUM_LLM_MODEL"]["source"] == "app"
        and by["PLENUM_LLM_MODEL"]["value"] == "us.anthropic.x"
    )
    assert (
        by["AWS_SECRET_ACCESS_KEY"]["value"] is None and by["AWS_SECRET_ACCESS_KEY"]["length"] == 11
    )
    assert "very-secret" not in str(fields)
    assert "AWS_SECRET_ACCESS_KEY" in p.read_text()
    cfg = agent_config()
    assert cfg.configured and cfg.provider == "bedrock" and cfg.model == "us.anthropic.x"
    # removing a key
    settings.update({"AWS_SECRET_ACCESS_KEY": None})
    assert not agent_config().configured
    try:
        settings.update({"PATH": "x"})
        raise AssertionError("accepted a non-setting")
    except ValueError:
        pass


def test_settings_routes(db, tmp_path, monkeypatch):
    monkeypatch.setenv("PLENUM_SECRETS_FILE", str(tmp_path / "s.env"))
    for k in (
        "PLENUM_LLM_PROVIDER",
        "PLENUM_LLM_MODEL",
        "ANTHROPIC_API_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    c = signed_in(build_app(TEST_URL))
    r = c.get("/api/settings/agent").json()
    assert r["config"]["configured"] is False and len(r["fields"]) == 10
    r = c.put(
        "/api/settings/agent", json={"PLENUM_LLM_MODEL": "claude-x", "ANTHROPIC_API_KEY": "sk-test"}
    ).json()
    assert r["config"]["configured"] is True and r["config"]["provider"] == "anthropic"
    assert "sk-test" not in c.get("/api/settings/agent").text
    assert c.put("/api/settings/agent", json={"HOME": "/"}).status_code == 400
    t = c.post("/api/settings/agent/test").json()
    assert t["ok"] is False and "error" in t  # no real network here; the error text comes back
    assert os.environ.get("ANTHROPIC_API_KEY") is None  # settings never leak into the process env
