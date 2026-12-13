"""Tests for bot_api_daily.transform: dates, validation, latest-N selection."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from bot_api_daily.config import DATA_POINTS
from bot_api_daily.models import DailyRate
from bot_api_daily.transform import (
    DataError,
    bangkok_today,
    latest_rates,
    parse_period,
    parse_rate,
    query_window,
    select_latest,
    to_daily_rates,
)


def business_days(n: int, start: date = date(2026, 11, 2)) -> list[tuple[str, str]]:
    """`n` raw (period, rate) pairs on consecutive weekdays, like the API would send."""
    pairs, day = [], start
    while len(pairs) < n:
        if day.weekday() < 5:
            pairs.append((day.isoformat(), f"33.{len(pairs):02d}"))
        day += timedelta(days=1)
    return pairs


# ── Dates (Decisions 1 and 5) ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("utc_time", "expected"),
    [
        (datetime(2026, 12, 13, 16, 59, tzinfo=UTC), date(2026, 12, 13)),  # 23:59 in Bangkok
        (datetime(2026, 12, 13, 17, 0, tzinfo=UTC), date(2026, 12, 14)),  # 00:00 in Bangkok
    ],
)
def test_today_is_a_bangkok_date(utc_time, expected):
    assert bangkok_today(utc_time) == expected


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        bangkok_today(datetime(2026, 12, 13, 20, 0))


def test_window_ends_today_and_looks_back_45_days():
    assert query_window(date(2026, 12, 14)) == (date(2026, 10, 30), date(2026, 12, 14))


@pytest.mark.parametrize("offset", range(7))  # run the window from every day of the week
def test_window_leaves_room_for_20_points_plus_10_holidays(offset):
    start, end = query_window(date(2026, 12, 7) + timedelta(days=offset))
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    weekdays = sum(1 for d in days if d.weekday() < 5)
    assert weekdays >= DATA_POINTS + 10


# ── parse_period ─────────────────────────────────────────────────────────────


def test_period_parses_iso_date():
    assert parse_period("2026-12-01") == date(2026, 12, 1)


@pytest.mark.parametrize(
    "bad", ["01/12/2026", "20261201", "2026-12-32", "2026-1-5", " 2026-12-01", "", None]
)
def test_bad_period_is_rejected(bad):
    with pytest.raises(DataError, match="expected YYYY-MM-DD"):
        parse_period(bad)


# ── parse_rate (Decision 7) ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("33.1234", Decimal("33.1234")),
        (33.1, Decimal("33.1")),  # a JSON number arrives as float: no float noise kept
        (" 33.5 ", Decimal("33.5")),
        ("20", Decimal("20")),  # range edges are allowed
        ("50", Decimal("50")),
    ],
)
def test_valid_rate_is_parsed_exactly(raw, expected):
    assert parse_rate(raw) == expected


@pytest.mark.parametrize(
    "bad", ["19.99", "50.01", "-33.1", "abc", "", None, True, "NaN", "Infinity"]
)
def test_unbelievable_or_broken_rate_is_rejected(bad):
    with pytest.raises(DataError):
        parse_rate(bad)


# ── Batches ──────────────────────────────────────────────────────────────────


def test_error_message_names_the_broken_date():
    with pytest.raises(DataError, match="2026-12-02"):
        to_daily_rates([("2026-12-01", "33.10"), ("2026-12-02", "999")])


def test_select_latest_keeps_newest_n_oldest_first():
    rates = to_daily_rates(business_days(25))
    shuffled = rates[::2] + rates[1::2]  # API order should not matter

    latest = select_latest(shuffled, n=20)

    assert latest == rates[-20:]


def test_fewer_points_than_requested_returns_what_exists():
    assert len(select_latest(to_daily_rates(business_days(5)), n=20)) == 5


def test_duplicate_dates_are_rejected():
    rate = DailyRate(period=date(2026, 12, 1), thb_per_usd=Decimal("33.1"))
    with pytest.raises(DataError, match="same date more than once"):
        select_latest([rate, rate])


def test_n_must_be_positive():
    with pytest.raises(ValueError):
        select_latest([], n=0)


def test_latest_rates_runs_the_whole_transform():
    latest = latest_rates(business_days(30))

    assert len(latest) == DATA_POINTS
    assert latest[-1].period == date.fromisoformat(business_days(30)[-1][0])
