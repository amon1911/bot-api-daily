"""Tests for bot_api_daily.storage: idempotent append, revisions, atomicity, run log."""

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from bot_api_daily.models import DailyRate
from bot_api_daily.storage import log_run, open_db, save_rates

FETCHED_AT = datetime(2026, 12, 13, 11, 0, tzinfo=UTC)


def rate(day: int, value: str) -> DailyRate:
    return DailyRate(period=date(2026, 12, day), thb_per_usd=Decimal(value))


def stored_rows(conn: sqlite3.Connection) -> list[tuple[str, float]]:
    return conn.execute("SELECT period, thb_per_usd FROM usd_thb_daily ORDER BY period").fetchall()


@pytest.fixture
def conn(tmp_path):
    with open_db(tmp_path / "test.db") as connection:
        yield connection


# ── Setup ────────────────────────────────────────────────────────────────────


def test_open_db_creates_folder_file_and_tables(tmp_path):
    db_path = tmp_path / "nested" / "folder" / "rates.db"
    with open_db(db_path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert db_path.exists()
    assert {"usd_thb_daily", "ingestion_log"} <= tables


def test_open_db_closes_the_connection(tmp_path):
    with open_db(tmp_path / "test.db") as connection:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


# ── Idempotent append (Decision 2) ───────────────────────────────────────────


def test_first_load_inserts_every_row(conn):
    result = save_rates(conn, [rate(1, "33.10"), rate(2, "33.20")], FETCHED_AT)
    assert result.inserted == 2
    assert stored_rows(conn) == [("2026-12-01", 33.10), ("2026-12-02", 33.20)]


def test_rerun_with_same_data_changes_nothing(conn):
    rates = [rate(1, "33.10"), rate(2, "33.20")]
    save_rates(conn, rates, FETCHED_AT)

    result = save_rates(conn, rates, FETCHED_AT)

    assert result.inserted == 0
    assert len(stored_rows(conn)) == 2


def test_overlapping_window_appends_only_new_dates(conn):
    save_rates(conn, [rate(1, "33.10"), rate(2, "33.20")], FETCHED_AT)

    result = save_rates(conn, [rate(2, "33.20"), rate(3, "33.30")], FETCHED_AT)

    assert result.inserted == 1
    assert [period for period, _ in stored_rows(conn)] == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_empty_batch_is_a_no_op(conn):
    assert save_rates(conn, [], FETCHED_AT).inserted == 0


# ── Revisions (Decision 3) ───────────────────────────────────────────────────


def test_revised_rate_is_reported_but_not_overwritten(conn, caplog):
    save_rates(conn, [rate(1, "33.10")], FETCHED_AT)

    result = save_rates(conn, [rate(1, "33.15")], FETCHED_AT)

    assert result.revised == [date(2026, 12, 1)]
    assert stored_rows(conn) == [("2026-12-01", 33.10)]
    assert "differs from the stored value" in caplog.text


# ── Bad data never reaches the DB (Decision 7) ───────────────────────────────


def test_bad_row_fails_loudly_and_saves_nothing_from_the_batch(conn):
    batch = [rate(1, "33.10"), rate(2, "-1")]  # second row breaks CHECK (thb_per_usd > 0)

    with pytest.raises(sqlite3.IntegrityError):
        save_rates(conn, batch, FETCHED_AT)

    assert stored_rows(conn) == []  # the good row was rolled back too


# ── Run log ──────────────────────────────────────────────────────────────────


def test_successful_and_failed_runs_are_both_logged(conn):
    log_run(
        conn,
        run_at=FETCHED_AT,
        status="success",
        window_start=date(2026, 10, 29),
        window_end=date(2026, 12, 13),
        rows_fetched=20,
        rows_inserted=20,
    )
    log_run(conn, run_at=FETCHED_AT, status="failed", error="HTTP 401")

    rows = conn.execute(
        "SELECT status, window_start, rows_inserted, error FROM ingestion_log ORDER BY run_id"
    ).fetchall()
    assert rows == [("success", "2026-10-29", 20, None), ("failed", None, None, "HTTP 401")]


def test_unknown_run_status_is_rejected(conn):
    with pytest.raises(sqlite3.IntegrityError):
        log_run(conn, run_at=FETCHED_AT, status="ok")


def test_runs_in_the_same_second_stay_distinguishable(conn):
    # The run/row link is run_at = fetched_at, so timestamps keep microseconds.
    first = datetime(2026, 12, 13, 11, 0, 0, 100, tzinfo=UTC)
    second = datetime(2026, 12, 13, 11, 0, 0, 200, tzinfo=UTC)
    save_rates(conn, [rate(1, "33.5")], fetched_at=first)
    log_run(conn, run_at=first, status="success")
    log_run(conn, run_at=second, status="success")
    linked = conn.execute(
        "SELECT count(*) FROM usd_thb_daily d JOIN ingestion_log l ON l.run_at = d.fetched_at"
    ).fetchone()[0]
    assert linked == 1  # the row belongs to the first run only
