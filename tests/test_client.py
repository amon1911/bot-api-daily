"""Tests for bot_api_daily.client, driven by real BOT API responses saved on 2026-12-13."""

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

from bot_api_daily.client import ApiError, date_chunks, fetch_rates
from bot_api_daily.transform import latest_rates

FIXTURES = Path(__file__).parent / "fixtures"
API_KEY = "test-key"


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def real_rows() -> dict[str, str]:
    """Every real (period -> rate) row we saved, 2026-10-29 .. 2026-12-13."""
    rows = {}
    for name in ["ok_2026-10-29_to_2026-11-12.json", "ok_2026-11-12_to_2026-12-13.json"]:
        for row in fixture_json(name)["result"]["data"]["data_detail"]:
            rows[row["period"]] = row["rate"]
    return rows


def fake_bot_api(request: httpx.Request) -> httpx.Response:
    """Behaves like the real API, built from real data: auth, 31-day limit, newest first."""
    if request.headers.get("Authorization") != API_KEY:
        return httpx.Response(403, json=fixture_json("err_403_bad_token.json"))

    start = date.fromisoformat(request.url.params["start_period"])
    end = date.fromisoformat(request.url.params["end_period"])
    if (end - start).days + 1 > 31:
        return httpx.Response(400, json=fixture_json("err_400_range_over_31_days.json"))

    payload = fixture_json("ok_2026-11-12_to_2026-12-13.json")
    detail = [
        {"period": p, "rate": r}
        for p, r in sorted(real_rows().items(), reverse=True)
        if start <= date.fromisoformat(p) <= end
    ]
    payload["result"]["data"]["data_detail"] = detail or [{"period": "", "rate": ""}]
    return httpx.Response(200, json=payload)


def fetch(start: date, end: date, handler=fake_bot_api, key: str = API_KEY, sleeps=None):
    return fetch_rates(
        key,
        start,
        end,
        transport=httpx.MockTransport(handler),
        sleep=(sleeps.append if sleeps is not None else lambda s: None),
    )


# ── Splitting the window (API limit: 31 days per request) ────────────────────


def test_45_day_window_becomes_two_requests():
    assert date_chunks(date(2026, 10, 29), date(2026, 12, 13), 31) == [
        (date(2026, 10, 29), date(2026, 11, 28)),
        (date(2026, 11, 29), date(2026, 12, 13)),
    ]


@pytest.mark.parametrize("length", [1, 30, 31, 32, 62, 63, 100])
def test_chunks_cover_the_range_exactly_and_respect_the_limit(length):
    start = date(2026, 1, 1)
    end = start + timedelta(days=length - 1)

    chunks = date_chunks(start, end, 31)

    assert chunks[0][0] == start and chunks[-1][1] == end
    for (_, prev_end), (next_start, _) in zip(chunks, chunks[1:], strict=False):
        assert next_start == prev_end + timedelta(days=1)  # no gap, no overlap
    assert all((e - s).days + 1 <= 31 for s, e in chunks)


def test_empty_range_makes_no_chunks():
    assert date_chunks(date(2026, 12, 2), date(2026, 12, 1), 31) == []


# ── Happy path on real data ──────────────────────────────────────────────────


def test_full_window_returns_every_business_day_once():
    pairs = fetch(date(2026, 10, 29), date(2026, 12, 13))

    periods = [p for p, _ in pairs]
    assert len(periods) == len(set(periods)) == 30
    assert ("2026-12-11", "34.0140000") in pairs


def test_holidays_and_weekends_are_simply_absent():
    periods = {p for p, _ in fetch(date(2026, 12, 5), date(2026, 12, 13))}
    assert "2026-12-07" not in periods  # substitute holiday for 5 Dec (Father's Day)
    assert "2026-12-10" not in periods  # Constitution Day
    assert periods == {"2026-12-08", "2026-12-09", "2026-12-11"}


def test_range_without_business_days_returns_nothing():
    """The real API answers a weekend-only range with a placeholder row {"", ""}."""
    assert fetch(date(2026, 12, 12), date(2026, 12, 13)) == []


def test_real_data_through_transform_gives_the_expected_20_points():
    rates = latest_rates(fetch(date(2026, 10, 29), date(2026, 12, 13)))

    assert len(rates) == 20
    assert rates[0].period == date(2026, 11, 12)
    assert rates[-1].period == date(2026, 12, 11)


def test_one_31_day_request_alone_would_miss_the_20th_point():
    """Why the window is 45 days, not 31: two holidays in December cost two points."""
    assert len(fetch(date(2026, 11, 13), date(2026, 12, 13))) == 19


# ── Failures that must not be retried ────────────────────────────────────────


def test_bad_token_fails_at_once_without_leaking_the_key():
    calls = []

    def handler(request):
        calls.append(request)
        return fake_bot_api(request)

    with pytest.raises(ApiError, match="HTTP 403: Access to this API has been disallowed") as info:
        fetch(date(2026, 12, 1), date(2026, 12, 1), handler=handler, key="wrong-secret-key")

    assert len(calls) == 1
    assert "wrong-secret-key" not in str(info.value)


def test_range_over_31_days_error_is_reported_clearly():
    def handler(request):
        return httpx.Response(400, json=fixture_json("err_400_range_over_31_days.json"))

    with pytest.raises(ApiError, match="Limit period is 31 days"):
        fetch(date(2026, 12, 1), date(2026, 12, 1), handler=handler)


# ── Failures that are retried ────────────────────────────────────────────────


def test_temporary_server_error_is_retried_then_succeeds():
    answers = iter([httpx.Response(503, text="Service Unavailable")])
    sleeps = []

    def handler(request):
        response = next(answers, None)
        return response if response is not None else fake_bot_api(request)

    pairs = fetch(date(2026, 12, 8), date(2026, 12, 9), handler=handler, sleeps=sleeps)

    assert len(pairs) == 2
    assert sleeps == [2]


def test_network_errors_give_up_after_three_attempts():
    sleeps = []

    def handler(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    with pytest.raises(ApiError, match="failed after 3 attempts.*ConnectTimeout"):
        fetch(date(2026, 12, 8), date(2026, 12, 9), handler=handler, sleeps=sleeps)

    assert sleeps == [2, 4]  # exponential backoff


# ── Surprising answers ───────────────────────────────────────────────────────


def test_non_json_answer_is_an_api_error():
    with pytest.raises(ApiError, match="not JSON"):
        fetch(
            date(2026, 12, 8),
            date(2026, 12, 8),
            handler=lambda r: httpx.Response(200, text="<html>"),
        )


def test_unexpected_shape_is_an_api_error():
    """The OpenAPI spec calls data_detail an object; if it ever really is one, fail loudly."""
    payload = {"result": {"data": {"data_detail": {"period": "2026-12-08", "rate": "33.9"}}}}
    with pytest.raises(ApiError, match="Unexpected response shape"):
        fetch(
            date(2026, 12, 8),
            date(2026, 12, 8),
            handler=lambda r: httpx.Response(200, json=payload),
        )


def test_quota_exhausted_429_is_not_retried():
    sleeps = []
    with pytest.raises(ApiError, match="429.*quota"):
        fetch(
            date(2026, 12, 8),
            date(2026, 12, 9),
            handler=lambda r: httpx.Response(429, json={"error": "Too many requests"}),
            sleeps=sleeps,
        )
    assert sleeps == []  # retrying seconds later cannot help with an hourly quota


def test_corrupt_body_is_retried_like_a_network_error():
    def handler(request):
        raise httpx.DecodingError("bad gzip", request=request)

    with pytest.raises(ApiError, match="failed after 3 attempts.*DecodingError"):
        fetch(date(2026, 12, 8), date(2026, 12, 9), handler=handler, sleeps=[])


@pytest.mark.parametrize("max_days", [0, -1])
def test_chunk_size_below_one_is_rejected_instead_of_looping_forever(max_days):
    with pytest.raises(ValueError, match="at least 1"):
        date_chunks(date(2026, 12, 1), date(2026, 12, 31), max_days)
