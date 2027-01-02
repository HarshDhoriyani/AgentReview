import asyncio

import pytest

from app.utils.retry import retry_async


def test_retry_retries_transient_error_three_attempts() -> None:
    attempts = 0

    async def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("429 rate limit")
        return "ok"

    result = asyncio.run(
        retry_async(operation, max_attempts=3, initial_delay_seconds=0.001)
    )
    assert result == "ok"
    assert attempts == 3


def test_retry_honors_provider_retry_after_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    async def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("429 rate limit: Please try again in 4.05s.")
        return "ok"

    monkeypatch.setattr("app.utils.retry.asyncio.sleep", fake_sleep)
    result = asyncio.run(retry_async(operation))

    assert result == "ok"
    assert delays == [pytest.approx(4.15)]


@pytest.mark.parametrize(("hint", "seconds"), [
    ("try again in 224.999999ms", 0.224999999),
    ("try again in 14m24s", 864),
    ("try again in 1h 2m 3.5s", 3723.5),
    ('"retryDelay": "12s"', 12),
    ("Retry-After: 8", 8),
])
def test_retry_durations(hint, seconds):
    from app.utils.retry import classify_error

    error = classify_error(RuntimeError("429 " + hint))
    assert error.reason == "rate_limit"
    assert error.retry_after == pytest.approx(seconds)


def test_http_retry_after_precedes_message():
    import httpx
    from app.utils.retry import classify_error

    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(429, headers={"Retry-After": "20"}, request=request)
    error = httpx.HTTPStatusError("try again in 1s", request=request, response=response)
    assert classify_error(error).retry_after == 20


def test_http_date_retry_after(monkeypatch):
    from types import SimpleNamespace
    from app.utils.retry import classify_error

    monkeypatch.setattr("app.utils.retry.time.time", lambda: 0)
    error = RuntimeError("429 rate limited")
    error.response = SimpleNamespace(headers={"retry-after": "Thu, 01 Jan 1970 00:01:00 GMT"})
    assert classify_error(error).retry_after == 60


def test_groq_token_count_is_not_an_authentication_error():
    from app.utils.retry import classify_error

    error = RuntimeError("Rate limit reached. Used 401, Requested 1400. Try again in 0.5s")
    assert classify_error(error).reason == "rate_limit"


@pytest.mark.parametrize("error", [
    RuntimeError("429 requests per day. Please try again in 14m24s"),
    RuntimeError("429 Please try again in 61s"),
    RuntimeError("401 Unauthorized"),
    ValueError("validation failed at line 500"),
])
def test_skip_long_waits_and_permanent_errors(error):
    calls = []

    async def operation():
        calls.append(1)
        raise error

    with pytest.raises(type(error)):
        asyncio.run(retry_async(operation))
    assert len(calls) == 1
