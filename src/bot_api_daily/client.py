"""Extract step: call the BOT API and return raw (period, rate) pairs.

This is the only module that knows the API: its URL, auth header and JSON shape.
If BOT changes any of those, nothing outside this file should need to change.

Facts below were checked against real responses on 2026-12-13
(saved under tests/fixtures/), not only against the published OpenAPI spec.
"""

import logging
import time
from collections.abc import Callable
from datetime import date, timedelta

import httpx

from bot_api_daily.config import API_URL

log = logging.getLogger(__name__)

# A longer range gets HTTP 400 "Exceed limit period. Limit period is 31 days".
# We count both ends, the cautious reading of "31 days".
MAX_DAYS_PER_REQUEST = 31

TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 2  # waits 2 s, then 4 s

# Worth retrying: a temporary server problem.
# Not worth retrying: 400 (bad request), 401/403 (bad or unapproved token), and 429:
# the quota is 200 calls per hour, so retrying seconds later only burns more of it.
RETRYABLE_STATUS = {500, 502, 503, 504}


class ApiError(Exception):
    """The BOT API could not give us data: network, auth, server or response-shape problem.

    Messages must never include the API key.
    """


def fetch_rates(
    api_key: str,
    start: date,
    end: date,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[tuple[str, str]]:
    """Raw (period, rate) pairs for every business day BOT published in [start, end].

    The range is split into chunks the API accepts. `transport` and `sleep` exist
    so tests can fake the network and skip real waiting.
    """
    pairs: list[tuple[str, str]] = []
    with httpx.Client(
        headers={"Authorization": api_key},  # the raw token, no "Bearer" prefix
        timeout=TIMEOUT_SECONDS,
        transport=transport,
    ) as http:
        for chunk_start, chunk_end in date_chunks(start, end, MAX_DAYS_PER_REQUEST):
            log.info("Requesting %s .. %s", chunk_start, chunk_end)
            payload = _get_json(http, chunk_start, chunk_end, sleep)
            pairs.extend(_extract_pairs(payload))
    return pairs


def date_chunks(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Split [start, end] into back-to-back ranges of at most `max_days` days (ends included)."""
    if max_days < 1:
        raise ValueError("max_days must be at least 1")  # otherwise the loop never ends
    chunks = []
    while start <= end:
        chunk_end = min(start + timedelta(days=max_days - 1), end)
        chunks.append((start, chunk_end))
        start = chunk_end + timedelta(days=1)
    return chunks


def _get_json(http: httpx.Client, start: date, end: date, sleep: Callable[[float], None]) -> dict:
    """GET one chunk, retrying only failures that can heal by themselves."""
    params = {"start_period": start.isoformat(), "end_period": end.isoformat()}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = http.get(API_URL, params=params)
        # RequestError: timeout, DNS, connection reset, but also a corrupt body or redirect loop.
        except httpx.RequestError as e:
            problem = f"network error ({type(e).__name__})"
        else:
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as e:
                    raise ApiError(f"{start}..{end}: response is not JSON") from e
            problem = _describe(response)
            if response.status_code == 429:
                raise ApiError(f"{start}..{end}: {problem} (hourly quota used up; try next hour)")
            if response.status_code not in RETRYABLE_STATUS:
                raise ApiError(f"{start}..{end}: {problem}")

        if attempt < MAX_ATTEMPTS:
            wait = BACKOFF_SECONDS * 2 ** (attempt - 1)
            log.warning(
                "Attempt %d/%d failed: %s; retrying in %ss", attempt, MAX_ATTEMPTS, problem, wait
            )
            sleep(wait)

    raise ApiError(f"{start}..{end}: failed after {MAX_ATTEMPTS} attempts, last: {problem}")


def _describe(response: httpx.Response) -> str:
    """Short error text from the API's error body. The two shapes seen so far:
    400 -> {"moreInformation": [{"message": "..."}]},  403 -> {"error": "..."}.
    """
    try:
        body = response.json()
        message = body.get("error") or body["moreInformation"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        message = response.text[:200]
    return f"HTTP {response.status_code}: {message}"


def _extract_pairs(payload: dict) -> list[tuple[str, str]]:
    """Pull (period, rate) out of result.data.data_detail. Validation is Transform's job.

    Real data_detail is a list, newest first, business days only (the OpenAPI spec
    wrongly calls it an object). A range with no business day returns one placeholder
    row {"period": "", "rate": ""}, which is skipped here.
    """
    try:
        rows = payload["result"]["data"]["data_detail"]
        pairs = [(row["period"], row["rate"]) for row in rows]
    except (KeyError, TypeError) as e:
        raise ApiError(f"Unexpected response shape ({type(e).__name__}: {e})") from e
    return [pair for pair in pairs if pair != ("", "")]
