"""Extract step: call the BOT API and return raw (period, rate) pairs.

This is the only module that knows the API: its URL, auth header and JSON shape.
If BOT changes any of those, nothing outside this file should need to change.

The body is written once the contract in AGENTS.md ("UNVERIFIED") is confirmed
with a real response.
"""

from datetime import date


class ApiError(Exception):
    """The BOT API could not give us data: network, auth, server or response-shape problem.

    Messages must never include the API key.
    """


def fetch_rates(api_key: str, start: date, end: date) -> list[tuple[str, str]]:
    """Raw (period, rate) pairs for every business day BOT published in [start, end]."""
    raise NotImplementedError(
        "client.fetch_rates is waiting for the verified API contract (see AGENTS.md)"
    )
