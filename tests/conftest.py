"""Shared test setup."""

import os

import pytest


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Every test runs in an empty folder with a throwaway copy of the environment.

    A real `.env` on this machine can never leak into a test, and whatever a test
    loads (load_dotenv writes to os.environ) is thrown away afterwards.
    """
    monkeypatch.chdir(tmp_path)
    throwaway = {k: v for k, v in os.environ.items() if not k.startswith("BOT_")}
    monkeypatch.setattr(os, "environ", throwaway)
