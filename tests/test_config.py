from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from nightshift.config import Settings, load_dotenv, parse_dotenv


def test_parse_dotenv_skips_comments_and_unquotes() -> None:
    text = "# comment\n\nA=1\nB = two\nC=\"three\"\nD='four'\nE=\nnot a line\n"
    assert parse_dotenv(text) == {"A": "1", "B": "two", "C": "three", "D": "four", "E": ""}


def test_load_dotenv_never_overrides_the_real_environment(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("A=from_file\nB=from_file\n", encoding="utf-8")
    env = {"A": "from_process"}
    load_dotenv(env, start=tmp_path)
    assert env == {"A": "from_process", "B": "from_file"}


def test_for_host_picks_the_role_and_its_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    env = {"NS_CONTROL_DB_PASSWORD": "control-pw", "NS_DB_PORT": "5999"}
    settings = Settings.for_host("control", env)
    assert settings.db.user == "ns_control"
    assert settings.db.password == "control-pw"
    assert settings.db.port == 5999
    assert "ns_control" in settings.db.conninfo()
    assert "port=5999" in settings.db.conninfo()


def test_defaults_match_the_documented_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings.for_host("agent", {})
    assert settings.llm_mode == "mock"
    assert settings.llm_base_url == "https://api.groq.com/openai/v1"
    assert settings.planner_model == "openai/gpt-oss-120b"
    assert settings.max_call_tokens == 6000
    assert settings.price_input == Decimal("0.15")
    assert (settings.budget_steps, settings.budget_model_calls, settings.budget_seconds) == (25, 15, 600)
    assert settings.db.port == 5433


def test_from_env_requires_an_explicit_role() -> None:
    with pytest.raises(ValueError, match="NS_DB_USER"):
        Settings.from_env({})
    settings = Settings.from_env({"NS_DB_USER": "ns_agent", "NS_DB_PASSWORD": "pw", "NS_DB_HOST": "db"})
    assert (settings.db.user, settings.db.host) == ("ns_agent", "db")


def test_an_unknown_llm_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="NS_LLM_MODE"):
        Settings.from_env({"NS_DB_USER": "ns_agent", "NS_LLM_MODE": "yolo"})


def test_no_secret_appears_in_a_repr() -> None:
    settings = Settings.from_env(
        {
            "NS_DB_USER": "ns_agent",
            "NS_DB_PASSWORD": "db-secret-value",
            "NS_LLM_API_KEY": "llm-secret-value",
            "NS_CANARY": "canary-secret-value",
        }
    )
    shown = repr(settings)
    for secret in ("db-secret-value", "llm-secret-value", "canary-secret-value"):
        assert secret not in shown
