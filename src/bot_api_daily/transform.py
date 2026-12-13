"""Transform step: turn raw API values into validated DailyRate rows.

Pure functions only: no network, no disk, no clock. Every input is passed in,
so each rule can be tested on its own.

Not here yet: reading (period, rate) pairs out of the API's JSON. That waits for a
real response saved under tests/fixtures/ (see AGENTS.md, "UNVERIFIED").
"""

from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from bot_api_daily.config import DATA_POINTS, LOOKBACK_DAYS, MAX_RATE, MIN_RATE, TIMEZONE
from bot_api_daily.models import DailyRate


class DataError(Exception):
    """The API returned data we cannot trust. Nothing from this run should be saved."""


# ── Dates ────────────────────────────────────────────────────────────────────


def bangkok_today(now: datetime) -> date:
    """The calendar date in Bangkok at the moment `now` (Decision 5).

    Example: 2026-12-13 20:00 UTC is already 2026-12-14 in Bangkok (UTC+7).
    """
    if now.tzinfo is None:
        # A naive datetime would be read as the machine's local time, which may not be Bangkok.
        raise ValueError("`now` must be timezone-aware, e.g. datetime.now(UTC)")
    return now.astimezone(TIMEZONE).date()


def query_window(today: date) -> tuple[date, date]:
    """The calendar range to request from the API (Decision 1).

    Wider than 20 days because weekends and Thai holidays have no rate.
    """
    return today - timedelta(days=LOOKBACK_DAYS), today


# ── Single values ────────────────────────────────────────────────────────────


def parse_period(value: object) -> date:
    """Parse a 'YYYY-MM-DD' date. strptime is strict; date.fromisoformat also accepts '20261201'."""
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError as e:
        raise DataError(f"Bad period {value!r}: expected YYYY-MM-DD") from e


def parse_rate(value: object) -> Decimal:
    """Parse one THB-per-USD rate and check that it is believable (Decision 7)."""
    try:
        # str() first: Decimal(33.1) keeps float noise (33.10000000000000142...).
        rate = Decimal(str(value))
    except InvalidOperation as e:
        raise DataError(f"Rate {value!r} is not a number") from e

    # Decimal happily accepts "NaN" and "Infinity", and comparing NaN raises.
    if not rate.is_finite():
        raise DataError(f"Rate {value!r} is not a finite number")
    if not MIN_RATE <= rate <= MAX_RATE:
        raise DataError(f"Rate {rate} is outside the believable range {MIN_RATE}-{MAX_RATE}")
    return rate


# ── Batches ──────────────────────────────────────────────────────────────────


def to_daily_rates(raw: Iterable[tuple[object, object]]) -> list[DailyRate]:
    """Parse (period, rate) pairs. One bad pair fails the whole batch."""
    rates = []
    for period, value in raw:
        day = parse_period(period)
        try:
            rates.append(DailyRate(period=day, thb_per_usd=parse_rate(value)))
        except DataError as e:
            raise DataError(f"{day}: {e}") from e  # say which date broke
    return rates


def select_latest(rates: list[DailyRate], n: int = DATA_POINTS) -> list[DailyRate]:
    """The newest `n` rates, oldest first.

    Fewer than `n` is allowed (e.g. a brand-new data source); the caller decides
    whether that deserves a warning.
    """
    if n < 1:
        raise ValueError("n must be at least 1")  # rates[-0:] would return everything

    duplicates = sorted(day for day, count in Counter(r.period for r in rates).items() if count > 1)
    if duplicates:
        raise DataError(f"API returned the same date more than once: {duplicates}")

    return sorted(rates, key=lambda r: r.period)[-n:]


def latest_rates(raw: Iterable[tuple[object, object]], n: int = DATA_POINTS) -> list[DailyRate]:
    """The whole Transform step: parse and validate every pair, then keep the newest `n`."""
    return select_latest(to_daily_rates(raw), n)
