import asyncio
from collections.abc import Awaitable, Callable
import re
from typing import TypeVar


T = TypeVar("T")
_RETRY_DELAY_PATTERN = re.compile(
    r"(?:try again in|retry[- ]after[:\s]+)"
    r"\s*(\d+(?:\.\d+)?)\s*(milliseconds?|ms|seconds?|secs?|s)\b",
    re.IGNORECASE,
)


def is_transient_error(error: Exception) -> bool:
    """Return whether an exception represents a retryable provider failure."""

    name = type(error).__name__.lower()
    message = str(error).lower()
    return (
        "rate" in name
        or "timeout" in name
        or "tempor" in name
        or "429" in message
        or "500" in message
        or "502" in message
        or "503" in message
        or "504" in message
    )


def _provider_retry_delay(error: Exception) -> float | None:
    match = _RETRY_DELAY_PATTERN.search(str(error))
    if match is None:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if unit in {"ms", "millisecond", "milliseconds"}:
        return amount / 1000
    return amount


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    initial_delay_seconds: float = 0.25,
) -> T:
    """Retry a transient async operation with exponential backoff."""

    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    delay = initial_delay_seconds
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return await operation()
        except Exception as error:
            last_error = error
            if attempt == max_attempts - 1 or not is_transient_error(error):
                raise
            provider_delay = _provider_retry_delay(error)
            await asyncio.sleep(max(delay, provider_delay or 0) + 0.1)
            delay *= 2

    if last_error is not None:
        raise last_error
    raise RuntimeError("retry operation completed without a result")
