"""Data shapes shared between pipeline steps.

Transform produces these and Load consumes them, so neither step imports the other.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class DailyRate:
    """One BOT reference rate: THB per 1 USD on a Bangkok business day."""

    period: date
    thb_per_usd: Decimal
