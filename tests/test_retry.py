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
