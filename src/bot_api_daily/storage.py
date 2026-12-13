"""Load step: append rates to SQLite without duplicates, and log every run."""

import logging
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from bot_api_daily.models import DailyRate

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS usd_thb_daily (
    period       TEXT PRIMARY KEY,                       -- 'YYYY-MM-DD', Bangkok business day
    thb_per_usd  REAL NOT NULL CHECK (thb_per_usd > 0),  -- THB per 1 USD
    fetched_at   TEXT NOT NULL                           -- UTC ISO-8601, when we fetched it
);

CREATE TABLE IF NOT EXISTS ingestion_log (
    run_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at         TEXT NOT NULL,                        -- UTC ISO-8601
    window_start   TEXT,
    window_end     TEXT,
    rows_fetched   INTEGER,
    rows_inserted  INTEGER,
    status         TEXT NOT NULL CHECK (status IN ('success', 'failed')),
    error          TEXT
);
"""

# ON CONFLICT(period) DO NOTHING skips only a duplicate date.
# INSERT OR IGNORE would also silently drop rows that break CHECK / NOT NULL,
# hiding bad data instead of failing loudly.
INSERT_RATE = """
INSERT INTO usd_thb_daily (period, thb_per_usd, fetched_at)
VALUES (?, ?, ?)
ON CONFLICT(period) DO NOTHING
"""


@dataclass(frozen=True)
class LoadResult:
    inserted: int
    revised: list[date]  # dates already stored with a different rate (kept, not overwritten)


@contextmanager
def open_db(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open the database (creating file, folder and tables if needed) and always close it.

    `with sqlite3.connect(...)` only commits or rolls back; it does NOT close the
    connection. An open connection keeps the file locked on Windows.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        yield conn
    finally:
        conn.close()


def save_rates(
    conn: sqlite3.Connection, rates: Sequence[DailyRate], fetched_at: datetime
) -> LoadResult:
    """Append rates for dates not stored yet. Existing dates are never overwritten.

    Runs as one transaction: if any row fails, none of this batch is saved.
    """
    if not rates:
        return LoadResult(inserted=0, revised=[])

    revised = _warn_about_revisions(conn, rates)
    with conn:  # commit on success, roll back on any error
        inserted = _insert_rates(conn, rates, fetched_at)
    return LoadResult(inserted=inserted, revised=revised)


def save_run(
    conn: sqlite3.Connection,
    rates: Sequence[DailyRate],
    *,
    run_at: datetime,
    window_start: date,
    window_end: date,
    rows_fetched: int,
) -> LoadResult:
    """Append the rates AND record the successful run, in one transaction.

    Either both land or neither does, so there are never saved rows without
    the run that saved them (the run_at = fetched_at link stays complete).
    """
    revised = _warn_about_revisions(conn, rates)
    with conn:
        inserted = _insert_rates(conn, rates, run_at)
        _insert_log(
            conn,
            run_at=run_at,
            status="success",
            window_start=window_start,
            window_end=window_end,
            rows_fetched=rows_fetched,
            rows_inserted=inserted,
            error=None,
        )
    return LoadResult(inserted=inserted, revised=revised)


def _warn_about_revisions(conn: sqlite3.Connection, rates: Sequence[DailyRate]) -> list[date]:
    revised = _find_revisions(conn, rates) if rates else []
    for period in revised:
        log.warning("BOT rate for %s differs from the stored value; keeping the stored one", period)
    return revised


def _insert_rates(
    conn: sqlite3.Connection, rates: Sequence[DailyRate], fetched_at: datetime
) -> int:
    """Insert inside the caller's transaction; return how many rows were new."""
    # Dates go in as ISO strings ourselves: Python 3.12 deprecated sqlite3's built-in
    # date adapters, and ISO text sorts in date order.
    rows = [
        (r.period.isoformat(), float(r.thb_per_usd), fetched_at.isoformat(timespec="seconds"))
        for r in rates
    ]
    return conn.executemany(INSERT_RATE, rows).rowcount if rows else 0


def _find_revisions(conn: sqlite3.Connection, rates: Sequence[DailyRate]) -> list[date]:
    """Dates that are already stored but with a different rate than the API now gives."""
    periods = [r.period for r in rates]
    stored = dict(
        conn.execute(
            "SELECT period, thb_per_usd FROM usd_thb_daily WHERE period BETWEEN ? AND ?",
            (min(periods).isoformat(), max(periods).isoformat()),
        ).fetchall()
    )
    revised = []
    for r in rates:
        key = r.period.isoformat()
        if key in stored and stored[key] != float(r.thb_per_usd):
            revised.append(r.period)
    return revised


def log_run(
    conn: sqlite3.Connection,
    *,
    run_at: datetime,
    status: str,
    window_start: date | None = None,
    window_end: date | None = None,
    rows_fetched: int | None = None,
    rows_inserted: int | None = None,
    error: str | None = None,
) -> None:
    """Record one pipeline run, successful or not.

    Uses its own transaction, so a failed run is still logged after its data
    transaction has been rolled back.
    """
    with conn:
        _insert_log(
            conn,
            run_at=run_at,
            status=status,
            window_start=window_start,
            window_end=window_end,
            rows_fetched=rows_fetched,
            rows_inserted=rows_inserted,
            error=error,
        )


def _insert_log(
    conn: sqlite3.Connection,
    *,
    run_at: datetime,
    status: str,
    window_start: date | None,
    window_end: date | None,
    rows_fetched: int | None,
    rows_inserted: int | None,
    error: str | None,
) -> None:
    """Insert one run-log row inside the caller's transaction."""
    conn.execute(
        """
            INSERT INTO ingestion_log
                (run_at, window_start, window_end, rows_fetched, rows_inserted, status, error)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
        (
            run_at.isoformat(timespec="seconds"),
            window_start.isoformat() if window_start else None,
            window_end.isoformat() if window_end else None,
            rows_fetched,
            rows_inserted,
            status,
            error,
        ),
    )
