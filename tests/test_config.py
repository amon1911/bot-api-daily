"""Tests for bot_api_daily.config."""

import os
import re
import sys

import pytest

from bot_api_daily import config
from bot_api_daily.config import ConfigError, load_settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Each test runs in an empty folder with a throwaway copy of the environment.

    A real `.env` on this machine can never leak into a test, and whatever a test
    loads (load_dotenv writes to os.environ) is thrown away afterwards.
    """
    monkeypatch.chdir(tmp_path)
    throwaway = {k: v for k, v in os.environ.items() if not k.startswith("BOT_")}
    monkeypatch.setattr(os, "environ", throwaway)


# ── API key ──────────────────────────────────────────────────────────────────


def test_missing_api_key_fails_with_clear_message():
    with pytest.raises(ConfigError, match="BOT_API_KEY"):
        load_settings()


def test_api_key_whitespace_is_stripped(monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", "  abc123 \n")
    assert load_settings().api_key == "abc123"


def test_api_key_is_read_from_env_file(tmp_path):
    (tmp_path / ".env").write_text("BOT_API_KEY=from-file\n")
    assert load_settings().api_key == "from-file"


def test_real_environment_wins_over_env_file(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("BOT_API_KEY=from-file\n")
    monkeypatch.setenv("BOT_API_KEY", "from-env")
    assert load_settings().api_key == "from-env"


def test_api_key_never_appears_in_repr(monkeypatch):
    monkeypatch.setenv("BOT_API_KEY", "super-secret")
    assert "super-secret" not in repr(load_settings())


# ── DB path ──────────────────────────────────────────────────────────────────


def test_db_filename_follows_the_brief():
    assert re.fullmatch(r"bot_api_daily_[A-Za-z]+\.db", config.DB_FILENAME)


def test_default_db_path_is_inside_the_venv(monkeypatch, tmp_path):
    venv = tmp_path / ".venv"
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "system-python"))
    assert config.default_db_path() == venv / config.DB_FILENAME


def test_outside_a_venv_fails_instead_of_guessing(monkeypatch):
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)
    with pytest.raises(ConfigError, match="virtual environment"):
        config.default_db_path()


def test_db_path_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("BOT_API_KEY", "k")
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "custom.db"))
    assert load_settings().db_path == tmp_path / "custom.db"
