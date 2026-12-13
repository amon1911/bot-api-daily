"""Tests for bot_api_daily.report: the numbers, read-only access and the command line."""

import json
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from bot_api_daily.models import DailyRate
from bot_api_daily.report import (
    baht_direction,
    gold_impact,
    main,
    open_read_only,
    read_rates,
    read_runs,
    summarize,
)
from bot_api_daily.storage import log_run, open_db, save_rates

# The 20 points of the real run on 2026-12-13, oldest first.
REAL_RATES = [
    ("2026-11-12", 33.776), ("2026-11-13", 33.859), ("2026-11-16", 33.864),
    ("2026-11-17", 33.831), ("2026-11-18", 33.887), ("2026-11-19", 33.982),
    ("2026-11-20", 33.953), ("2026-11-23", 33.993), ("2026-11-24", 33.944),
    ("2026-11-25", 34.025), ("2026-11-26", 34.014), ("2026-11-27", 33.975),
    ("2026-11-30", 33.858), ("2026-12-01", 33.88), ("2026-12-02", 33.991),
    ("2026-12-03", 33.973), ("2026-12-04", 33.994), ("2026-12-08", 33.9),
    ("2026-12-09", 33.871), ("2026-12-11", 34.014),
]  # fmt: skip
NO_RUNS = {"last_run": None, "last_success_at": None}
TODAY = date(2026, 12, 14)
RUN_AT = datetime(2026, 12, 13, 17, 0, tzinfo=UTC)


@pytest.fixture
def real_report():
    return summarize(REAL_RATES, today=TODAY, runs=NO_RUNS)


@pytest.fixture
def db_path(tmp_path):
    """A DB written by the real storage code, holding the 20 real points and one run."""
    path = tmp_path / "rates.db"
    rates = [DailyRate(date.fromisoformat(p), Decimal(str(v))) for p, v in REAL_RATES]
    with open_db(path) as conn:
        save_rates(conn, rates, fetched_at=RUN_AT)
        log_run(conn, run_at=RUN_AT, status="success", rows_fetched=30, rows_inserted=20)
    return path


# ── summarize: checked against the figures in the user guide ────────────────


def test_latest_and_day_change(real_report):
    assert real_report["latest"] == {"period": "2026-12-11", "thb_per_usd": 34.014}
    assert real_report["day_change"] == {
        "from": "2026-12-09",
        "to": "2026-12-11",
        "thb": 0.143,
        "pct": 0.42,
        "baht": "weakened",
    }


def test_window_change_over_20_points(real_report):
    assert real_report["points"] == 20
    assert real_report["window_change"] == {
        "from": "2026-11-12",
        "to": "2026-12-11",
        "thb": 0.238,
        "pct": 0.7,
        "baht": "weakened",
    }


def test_range_and_mean(real_report):
    assert real_report["low"] == {"period": "2026-11-12", "thb_per_usd": 33.776}
    assert real_report["high"] == {"period": "2026-11-25", "thb_per_usd": 34.025}
    assert real_report["mean"] == 33.9292


def test_series_is_newest_first_with_daily_change(real_report):
    series = real_report["series"]
    assert len(series) == 20
    assert series[0] == {"period": "2026-12-11", "thb_per_usd": 34.014, "change_thb": 0.143}
    assert series[-1] == {"period": "2026-11-12", "thb_per_usd": 33.776, "change_thb": None}


def test_freshness_counts_calendar_days_and_carries_the_run_log():
    runs = {"last_run": {"status": "failed"}, "last_success_at": "2026-12-10T10:00:00+00:00"}
    report = summarize(REAL_RATES, today=TODAY, runs=runs)
    assert report["freshness"] == {
        "today_bangkok": "2026-12-14",
        "days_since_latest": 3,
        "last_run": {"status": "failed"},
        "last_success_at": "2026-12-10T10:00:00+00:00",
    }


def test_no_gold_section_without_a_spot_price(real_report):
    assert "gold" not in real_report


def test_needs_two_rates_to_describe_a_move():
    with pytest.raises(ValueError, match="at least 2"):
        summarize(REAL_RATES[:1], today=TODAY, runs=NO_RUNS)


@pytest.mark.parametrize(
    ("move", "expected"),
    [(0.1, "weakened"), (-0.1, "strengthened"), (0.0, "unchanged")],
)
def test_more_baht_per_dollar_means_a_weaker_baht(move, expected):
    assert baht_direction(move) == expected


# ── gold: the sensitivity shown in the user guide calculator ─────────────────


def test_gold_impact_at_a_hypothetical_spot_of_4000():
    gold = gold_impact(4000, rate=34.014, window_move=0.238)
    assert gold["thb_change_per_0_10_fx_move"] == 189
    assert gold["thb_change_from_window_fx_move"] == 450
    assert gold["thb_per_baht_weight"] == 64348


def test_gold_section_appears_with_a_spot_price():
    report = summarize(REAL_RATES, today=TODAY, runs=NO_RUNS, spot=4000)
    assert report["gold"]["spot_usd_per_oz"] == 4000


# ── reading the database ─────────────────────────────────────────────────────


def test_reads_latest_points_oldest_first(db_path):
    conn = open_read_only(db_path)
    try:
        assert read_rates(conn, 3) == REAL_RATES[-3:]
        assert read_runs(conn) == {
            "last_run": {
                "run_at": "2026-12-13T17:00:00+00:00",
                "status": "success",
                "rows_inserted": 20,
                "error": None,
            },
            "last_success_at": "2026-12-13T17:00:00+00:00",
        }
    finally:
        conn.close()


def test_connection_refuses_every_write(db_path):
    conn = open_read_only(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM usd_thb_daily")
    finally:
        conn.close()


def test_missing_database_is_an_error_and_is_not_created(tmp_path):
    missing = tmp_path / "nope.db"
    with pytest.raises(FileNotFoundError, match="bot-api-daily"):
        open_read_only(missing)
    assert not missing.exists()


# ── command line ─────────────────────────────────────────────────────────────


def test_main_prints_json_report(db_path, monkeypatch, capsys):
    monkeypatch.setenv("BOT_DB_PATH", str(db_path))
    assert main(["--spot", "4000"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["latest"]["thb_per_usd"] == 34.014
    assert report["freshness"]["last_run"]["status"] == "success"
    assert report["gold"]["thb_change_per_0_10_fx_move"] == 189


def test_main_respects_points(db_path, monkeypatch, capsys):
    monkeypatch.setenv("BOT_DB_PATH", str(db_path))
    assert main(["--points", "5"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["points"] == 5
    assert report["window_change"]["from"] == "2026-12-03"


def test_main_returns_1_when_there_is_no_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "nope.db"))
    assert main([]) == 1
    assert capsys.readouterr().out == ""


def test_main_returns_1_when_fewer_than_two_rates_are_stored(tmp_path, monkeypatch):
    path = tmp_path / "empty.db"
    with open_db(path):
        pass
    monkeypatch.setenv("BOT_DB_PATH", str(path))
    assert main([]) == 1


@pytest.mark.parametrize(
    "args", [["--points", "1"], ["--spot", "0"], ["--spot", "-5"], ["--spot", "nan"]]
)
def test_bad_arguments_exit_with_2(args):
    with pytest.raises(SystemExit) as exit_info:
        main(args)
    assert exit_info.value.code == 2
