"""Tests for bot_api_daily.cli: wiring, exit codes and the run log. No network."""

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from bot_api_daily import cli, client
from bot_api_daily.client import ApiError
from bot_api_daily.storage import open_db

NOW = datetime(2026, 12, 13, 17, 0, tzinfo=UTC)  # 00:00 on 2026-12-14 in Bangkok


def healthy_api(start: date, end: date) -> list[tuple[str, str]]:
    """A fake fetcher behaving like a healthy API: one rate per weekday in the window."""
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [(d.isoformat(), "33.50") for d in days if d.weekday() < 5]


def failing_api(error: Exception):
    def fetch(start: date, end: date):
        raise error

    return fetch


def saved_rate_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM usd_thb_daily").fetchone()[0]


def run_log(conn) -> list[tuple]:
    return conn.execute(
        "SELECT status, rows_inserted, error FROM ingestion_log ORDER BY run_id"
    ).fetchall()


@pytest.fixture
def conn(tmp_path):
    with open_db(tmp_path / "test.db") as connection:
        yield connection


# ── Happy path ───────────────────────────────────────────────────────────────


def test_successful_run_saves_20_rows_and_logs_it(conn, capsys):
    assert cli.run(conn, healthy_api, NOW) == 0

    assert saved_rate_count(conn) == 20
    assert run_log(conn) == [("success", 20, None)]
    assert capsys.readouterr().out.startswith("OK:")


def test_fetcher_is_asked_for_the_bangkok_window(conn):
    asked = []

    def recording_api(start, end):
        asked.append((start, end))
        return healthy_api(start, end)

    cli.run(conn, recording_api, NOW)

    assert asked == [(date(2026, 10, 30), date(2026, 12, 14))]


def test_second_run_saves_nothing_new_but_is_still_logged(conn):
    cli.run(conn, healthy_api, NOW)
    assert cli.run(conn, healthy_api, NOW) == 0

    assert saved_rate_count(conn) == 20
    assert run_log(conn) == [("success", 20, None), ("success", 0, None)]


def test_fewer_than_20_points_warns_but_succeeds(conn, caplog):
    def short_api(start, end):
        return healthy_api(start, end)[-5:]

    assert cli.run(conn, short_api, NOW) == 0
    assert "Only 5 of 20 data points" in caplog.text


# ── Failures: exit 1, nothing saved, failure logged ─────────────────────────


def test_api_failure_is_logged_and_exits_1(conn):
    assert cli.run(conn, failing_api(ApiError("HTTP 401")), NOW) == 1

    assert saved_rate_count(conn) == 0
    assert run_log(conn) == [("failed", None, "ApiError: HTTP 401")]


def test_one_bad_value_saves_nothing(conn):
    def api_with_bad_row(start, end):
        pairs = healthy_api(start, end)
        pairs[-1] = (pairs[-1][0], "999")
        return pairs

    assert cli.run(conn, api_with_bad_row, NOW) == 1

    assert saved_rate_count(conn) == 0
    assert run_log(conn)[0][0] == "failed"
    assert "DataError" in run_log(conn)[0][2]


def test_empty_answer_is_a_failure_not_a_quiet_success(conn):
    assert cli.run(conn, lambda start, end: [], NOW) == 1
    assert "no rates" in run_log(conn)[0][2]


def test_unexpected_error_is_logged_with_traceback(conn, caplog):
    assert cli.run(conn, failing_api(RuntimeError("boom")), NOW) == 1

    assert run_log(conn) == [("failed", None, "RuntimeError: boom")]
    assert "Traceback" in caplog.text


# ── main(): configuration and end-to-end wiring ─────────────────────────────


def test_main_without_api_key_exits_2(caplog):
    assert cli.main() == 2
    assert "BOT_API_KEY" in caplog.text


def test_main_runs_end_to_end(monkeypatch, tmp_path):
    db_path = tmp_path / "e2e.db"
    monkeypatch.setenv("BOT_API_KEY", "test-key")
    monkeypatch.setenv("BOT_DB_PATH", str(db_path))

    def fake_fetch_rates(api_key, start, end):
        assert api_key == "test-key"  # the key from the environment reaches the client
        return healthy_api(start, end)

    monkeypatch.setattr(client, "fetch_rates", fake_fetch_rates)

    assert cli.main() == 0
    with open_db(db_path) as conn:
        assert saved_rate_count(conn) == 20


# ── Database problems ────────────────────────────────────────────────────────


@pytest.fixture
def locked_db(tmp_path):
    """A DB whose write lock is held by another program, like DB Browser with an unsaved edit."""
    db_path = tmp_path / "locked.db"
    with open_db(db_path):
        pass
    other_program = sqlite3.connect(db_path)
    other_program.execute("BEGIN IMMEDIATE")  # take the write lock and keep it
    yield db_path
    other_program.rollback()
    other_program.close()


def test_locked_db_fails_cleanly_instead_of_crashing(locked_db, caplog):
    conn = sqlite3.connect(locked_db, timeout=0.1)  # short wait so the test stays fast
    try:
        assert cli.run(conn, healthy_api, now=NOW) == 1  # returns, does not raise
    finally:
        conn.close()
    assert "database is locked" in caplog.text
    assert "Could not record the failed run" in caplog.text


def test_locked_db_saves_nothing(locked_db, tmp_path):
    conn = sqlite3.connect(locked_db, timeout=0.1)
    try:
        cli.run(conn, healthy_api, now=NOW)
    finally:
        conn.close()
    with open_db(locked_db) as check:  # the lock is still held, but reading works
        assert saved_rate_count(check) == 0


def test_rates_are_never_saved_without_their_run_log(conn):
    # Make only the success log row fail, after the rates were inserted in the same transaction.
    conn.executescript(
        """
        CREATE TRIGGER refuse_success_log BEFORE INSERT ON ingestion_log
        WHEN NEW.status = 'success'
        BEGIN SELECT RAISE(ABORT, 'log write failed'); END;
        """
    )
    assert cli.run(conn, healthy_api, now=NOW) == 1
    assert saved_rate_count(conn) == 0  # rolled back together with the log row
    assert run_log(conn) == [("failed", None, "IntegrityError: log write failed")]


def test_main_exits_1_when_the_db_cannot_be_opened(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("BOT_API_KEY", "test-key")
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path))  # a folder, not a file
    monkeypatch.setattr(client, "fetch_rates", lambda key, start, end: healthy_api(start, end))
    assert cli.main() == 1
    assert "Cannot use database" in caplog.text
