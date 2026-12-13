"""Read-only summary of the stored USD/THB rates, for people and AI agents.

`uv run bot-api-report` prints one JSON document: the latest rate, how it moved,
its range, whether the data is fresh and, with `--spot`, the effect on the Thai
gold price. An agent should quote these numbers, not redo the arithmetic itself.

The database is opened read-only, so this command can never change what the
pipeline stored.
"""

import argparse
import json
import logging
import math
import sqlite3
import sys
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from statistics import fmean
from typing import Any

from dotenv import find_dotenv, load_dotenv

from bot_api_daily.config import DATA_POINTS, TIMEZONE, ConfigError, resolve_db_path

log = logging.getLogger(__name__)

UNIT = "THB per 1 USD (BOT weighted-average interbank reference rate)"

# A baht-weight of 96.5% gold holds 15.244 g x 0.965 of pure gold; a troy ounce is 31.1035 g.
# So Thai price per baht-weight ≈ spot (USD/oz) x USD/THB x 0.473.
BAHT_WEIGHT_GRAMS = 15.244
GOLD_PURITY = 0.965
GRAMS_PER_TROY_OUNCE = 31.1035
OUNCES_PER_BAHT_WEIGHT = BAHT_WEIGHT_GRAMS * GOLD_PURITY / GRAMS_PER_TROY_OUNCE

Rate = tuple[str, float]  # ('YYYY-MM-DD', THB per USD), as stored


# ── Reading (I/O) ────────────────────────────────────────────────────────────


def open_read_only(db_path: Path) -> sqlite3.Connection:
    """Open an existing DB read-only. A missing file is an error, never created."""
    if not db_path.is_file():
        raise FileNotFoundError(f"No database at {db_path}. Run `uv run bot-api-daily` first.")
    # mode=ro makes SQLite itself refuse every write, whatever the SQL says.
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)


def read_rates(conn: sqlite3.Connection, points: int) -> list[Rate]:
    """The latest `points` stored rates, oldest first."""
    rows = conn.execute(
        "SELECT period, thb_per_usd FROM usd_thb_daily ORDER BY period DESC LIMIT ?", (points,)
    ).fetchall()
    return list(reversed(rows))


def read_runs(conn: sqlite3.Connection) -> dict[str, Any]:
    """The last run, whatever its outcome, and when the pipeline last succeeded."""
    last = conn.execute(
        "SELECT run_at, status, rows_inserted, error FROM ingestion_log"
        " ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    last_success_at = conn.execute(
        "SELECT max(run_at) FROM ingestion_log WHERE status = 'success'"
    ).fetchone()[0]
    last_run = None
    if last is not None:
        run_at, status, rows_inserted, error = last
        last_run = {
            "run_at": run_at,
            "status": status,
            "rows_inserted": rows_inserted,
            "error": error,
        }
    return {"last_run": last_run, "last_success_at": last_success_at}


# ── Summarizing (pure) ───────────────────────────────────────────────────────


def summarize(
    rates: Sequence[Rate], *, today: date, runs: dict[str, Any], spot: float | None = None
) -> dict[str, Any]:
    """Everything a reader needs to answer "where is USD/THB and where did it go".

    `rates` must be oldest first. Pure: the caller supplies today's date and the run log.
    """
    if len(rates) < 2:
        raise ValueError(f"Need at least 2 stored rates to describe a move, found {len(rates)}.")

    first, previous, latest = rates[0], rates[-2], rates[-1]
    window_move = latest[1] - first[1]
    latest_day = datetime.strptime(latest[0], "%Y-%m-%d").date()

    report: dict[str, Any] = {
        "unit": UNIT,
        "points": len(rates),
        "latest": _point(latest),
        "day_change": _move(previous, latest),
        "window_change": _move(first, latest),
        # min/max keep the earliest date on a tie.
        "low": _point(min(rates, key=lambda r: r[1])),
        "high": _point(max(rates, key=lambda r: r[1])),
        "mean": round(fmean(r[1] for r in rates), 4),
        "freshness": {
            "today_bangkok": today.isoformat(),
            "days_since_latest": (today - latest_day).days,
            **runs,
        },
        "series": _series_newest_first(rates),
    }
    if spot is not None:
        report["gold"] = gold_impact(spot, latest[1], window_move)
    return report


def gold_impact(spot: float, rate: float, window_move: float) -> dict[str, Any]:
    """How USD/THB feeds the Thai gold price per baht-weight, in baht. Estimates only."""
    return {
        "spot_usd_per_oz": spot,
        "formula": "spot x USD/THB x 0.473 (15.244 g x 96.5% / 31.1035 g per troy oz)",
        "thb_per_baht_weight": round(spot * rate * OUNCES_PER_BAHT_WEIGHT),
        "thb_change_per_0_10_fx_move": round(spot * OUNCES_PER_BAHT_WEIGHT * 0.10),
        "thb_change_from_window_fx_move": round(spot * OUNCES_PER_BAHT_WEIGHT * window_move),
        "note": "Estimate before dealer premium and buy/sell spread; not a quoted price.",
    }


def baht_direction(move: float) -> str:
    """More baht per dollar means the baht got weaker."""
    if move > 0:
        return "weakened"
    if move < 0:
        return "strengthened"
    return "unchanged"


def _point(rate: Rate) -> dict[str, Any]:
    return {"period": rate[0], "thb_per_usd": rate[1]}


def _move(start: Rate, end: Rate) -> dict[str, Any]:
    change = end[1] - start[1]
    return {
        "from": start[0],
        "to": end[0],
        "thb": round(change, 4),
        "pct": round(change / start[1] * 100, 2),
        "baht": baht_direction(change),
    }


def _series_newest_first(rates: Sequence[Rate]) -> list[dict[str, Any]]:
    series = []
    for i, (period, value) in enumerate(rates):
        change = None if i == 0 else round(value - rates[i - 1][1], 4)
        series.append({"period": period, "thb_per_usd": value, "change_thb": change})
    return series[::-1]


# ── Command line ─────────────────────────────────────────────────────────────


def main(argv: Sequence[str] | None = None) -> int:
    """Exit codes: 0 report printed, 1 no usable data, 2 bad arguments or configuration."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )
    args = _parse_args(argv)
    load_dotenv(find_dotenv(usecwd=True))

    try:
        db_path = resolve_db_path()
    except ConfigError as exc:
        log.error("%s", exc)
        return 2

    try:
        conn = open_read_only(db_path)
        try:
            rates = read_rates(conn, args.points)
            runs = read_runs(conn)
        finally:
            conn.close()
        report = summarize(rates, today=datetime.now(TIMEZONE).date(), runs=runs, spot=args.spot)
    except (FileNotFoundError, sqlite3.Error, ValueError) as exc:
        log.error("%s", exc)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="bot-api-report",
        description="Summarize the stored USD/THB rates as JSON. Never writes to the database.",
    )
    parser.add_argument(
        "--points",
        type=int,
        default=DATA_POINTS,
        help=f"how many of the latest stored business days to describe (default {DATA_POINTS})",
    )
    parser.add_argument(
        "--spot",
        type=float,
        help="gold spot price in USD per troy ounce, to estimate the effect on the Thai gold price",
    )
    args = parser.parse_args(argv)
    # parser.error exits with code 2, the same code the pipeline uses for bad configuration.
    if args.points < 2:
        parser.error("--points must be at least 2")
    if args.spot is not None and not (math.isfinite(args.spot) and args.spot > 0):
        parser.error("--spot must be a positive number")
    return args


if __name__ == "__main__":
    sys.exit(main())
