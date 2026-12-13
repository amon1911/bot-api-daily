"""Settings for the pipeline.

Two kinds of values live here:
- Constants: decisions about the data (see AGENTS.md "Decisions"). They change only
  through a reviewed code change.
- Settings: values that differ per machine (API key, DB path). They come from
  environment variables, optionally loaded from a local `.env` file.
"""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import find_dotenv, load_dotenv

# ── Constants ────────────────────────────────────────────────────────────────

# The brief fixes the file name: bot_api_daily_{candidate name in English}.db
CANDIDATE_NAME = "AmonsakSukchaem"
DB_FILENAME = f"bot_api_daily_{CANDIDATE_NAME}.db"

API_URL = "https://gateway.api.bot.or.th/Stat-ReferenceRate/v2/DAILY_REF_RATE/"

# Decision 5: "today" is a Bangkok date, whatever timezone the machine runs in.
TIMEZONE = ZoneInfo("Asia/Bangkok")

# Decision 1: 20 data points, not 20 calendar days. Weekends and Thai holidays
# have no rate, so we query a wider calendar window and keep the latest 20.
DATA_POINTS = 20
LOOKBACK_DAYS = 45

# Decision 7: a THB-per-USD rate outside this range means the data is broken.
MIN_RATE = 20
MAX_RATE = 50


# ── Settings ─────────────────────────────────────────────────────────────────


class ConfigError(Exception):
    """Required settings are missing or unusable."""


@dataclass(frozen=True)
class Settings:
    # repr=False keeps the key out of logs and tracebacks if Settings is ever printed.
    api_key: str = field(repr=False)
    db_path: Path


def load_settings() -> Settings:
    """Read settings from the environment, loading `.env` first if one exists.

    Real environment variables win over `.env` (load_dotenv does not override),
    so CI or a scheduler can inject secrets without a file.
    """
    # usecwd=True: look for .env from where the command runs, walking up.
    load_dotenv(find_dotenv(usecwd=True))

    api_key = os.getenv("BOT_API_KEY", "").strip()
    if not api_key:
        raise ConfigError("BOT_API_KEY is not set. Copy .env.example to .env and add your key.")

    return Settings(api_key=api_key, db_path=resolve_db_path())


def resolve_db_path() -> Path:
    """BOT_DB_PATH if set, else the default inside `.venv`.

    Needs no API key, so the read-only report can find the DB too.
    The caller loads `.env` first.
    """
    override = os.getenv("BOT_DB_PATH", "").strip()
    return Path(override) if override else default_db_path()


def default_db_path() -> Path:
    """The brief puts the DB inside the project's `.venv`.

    Under `uv run`, Python runs from that `.venv`, so `sys.prefix` points at it.
    This avoids guessing the folder from the current directory or this file's location.
    """
    if sys.prefix == sys.base_prefix:
        raise ConfigError(
            "Not running inside a virtual environment. "
            "Use `uv run bot-api-daily`, or set BOT_DB_PATH."
        )
    return Path(sys.prefix) / DB_FILENAME
