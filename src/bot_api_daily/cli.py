"""Entry point: run Extract -> Transform -> Load once, and record the outcome.

Exit codes:
  0  success
  1  the run failed; recorded in ingestion_log, unless the DB itself is unusable
     (locked, unwritable), in which case the reason goes to stderr only
  2  configuration problem (e.g. no API key); nothing ran

Logs go to stderr; the one-line result goes to stdout.
"""

import logging
import sqlite3
import sys
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime

from bot_api_daily import client, storage
from bot_api_daily.config import DATA_POINTS, ConfigError, load_settings
from bot_api_daily.transform import DataError, bangkok_today, latest_rates, query_window

log = logging.getLogger(__name__)

# The Extract step as the pipeline sees it: a date window in, raw (period, rate) pairs out.
# run() receives it as an argument, so tests can pass a fake and never touch the network.
Fetcher = Callable[[date, date], Iterable[tuple[object, object]]]

# Failures that happen in real operation. Anything else is a bug and gets a full traceback.
EXPECTED_ERRORS = (client.ApiError, DataError, sqlite3.Error)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )
    try:
        settings = load_settings()
    except ConfigError as e:
        log.error("%s", e)
        return 2

    def fetch(start: date, end: date) -> list[tuple[str, str]]:
        return client.fetch_rates(settings.api_key, start, end)

    log.info("Database: %s", settings.db_path)
    try:
        with storage.open_db(settings.db_path) as conn:
            return run(conn, fetch, now=datetime.now(UTC))
    except sqlite3.Error as e:
        # The DB cannot even be opened (bad path, no permission, corrupt file), so there
        # is nowhere to record this run. Say so clearly instead of crashing.
        log.error("Cannot use database %s: %s", settings.db_path, e)
        return 1


def run(conn: sqlite3.Connection, fetch: Fetcher, now: datetime) -> int:
    """One pipeline run. Every outcome, success or failure, is written to ingestion_log."""
    start, end = query_window(bangkok_today(now))
    log.info("Fetching USD/THB rates for %s .. %s (Bangkok dates)", start, end)

    try:
        raw = list(fetch(start, end))  # Extract
        rates = latest_rates(raw)  # Transform
        if not rates:
            # 45 calendar days always contain business days: an empty answer means trouble.
            raise DataError(f"API returned no rates for {start} .. {end}")
        result = storage.save_run(  # Load: the rates and this run's log row, all or nothing
            conn, rates, run_at=now, window_start=start, window_end=end, rows_fetched=len(raw)
        )
    except EXPECTED_ERRORS as e:
        log.error("Run failed: %s", e)
        return _record_failure(conn, now, start, end, e)
    except Exception as e:  # a bug: still record the failed run, and show the traceback
        log.exception("Run failed with an unexpected error")
        return _record_failure(conn, now, start, end, e)

    if len(rates) < DATA_POINTS:
        log.warning("Only %d of %d data points in this window", len(rates), DATA_POINTS)

    print(
        f"OK: {len(raw)} fetched, {len(rates)} kept, {result.inserted} new rows saved "
        f"(newest: {rates[-1].period})"
    )
    return 0


def _record_failure(
    conn: sqlite3.Connection, now: datetime, start: date, end: date, error: Exception
) -> int:
    try:
        storage.log_run(
            conn,
            run_at=now,
            status="failed",
            window_start=start,
            window_end=end,
            error=f"{type(error).__name__}: {error}",
        )
    except sqlite3.Error as log_error:
        # Typically the same problem that failed the run (e.g. the DB is locked by another
        # program). stderr is the only place left to report it.
        log.error("Could not record the failed run in ingestion_log: %s", log_error)
    return 1


if __name__ == "__main__":
    sys.exit(main())
