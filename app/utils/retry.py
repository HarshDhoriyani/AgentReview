"""Classify provider failures without persisting response bodies or credentials."""

import asyncio
import math
import re
import time
from collections.abc import Awaitable, Callable
from email.utils import parsedate_to_datetime
from typing import TypeVar

T = TypeVar("T")
MAX_RETRY_WAIT = 60
_DURATION = re.compile(
    r"(\d+(?:\.\d+)?)\s*(milliseconds?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d)",
    re.I,
)
_HINT = re.compile(r"""(?:try again in|retry in|retry[-_ ]?after|retryDelay)["'\s:=]+""", re.I)


class ProviderError(Exception):
    """Safe description shared by raised SDK errors and Agno error responses."""

    def __init__(self, reason: str, retry_after: float | None = None):
        self.reason = reason
        self.retry_after = retry_after
        super().__init__(reason)


class ProviderBlocked(ProviderError):
    """A previous call already exhausted retries for this review."""

    def __init__(self, failure: ProviderError):
        super().__init__(failure.reason, failure.retry_after)


def _seconds(value: str) -> float | None:
    value = value.strip().lower()
    total = 0.0
    pos = 0
    while match := _DURATION.match(value, pos):
        unit = match[2]
        factor = 0.001 if unit.startswith(("ms", "millisecond")) else {
            "s": 1, "m": 60, "h": 3600, "d": 86400,
        }[unit[0]]
        total += float(match[1]) * factor
        pos = match.end()
        while pos < len(value) and value[pos].isspace():
            pos += 1
    if pos:
        return total if math.isfinite(total) else None
    number = re.match(r"\d+(?:\.\d+)?", value)
    if number and math.isfinite(delay := float(number[0])):
        return delay
    return None


def _provider_retry_delay(error: BaseException) -> float | None:
    headers = getattr(getattr(error, "response", None), "headers", {}) or {}
    header = headers.get("Retry-After") or headers.get("retry-after")
    if header:
        seconds = _seconds(str(header))
        if seconds is not None:
            return seconds
        try:
            return max(0, parsedate_to_datetime(header).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    message = str(error)
    if hint := _HINT.search(message):
        return _seconds(message[hint.end():])
    return None


def classify_error(error: BaseException) -> ProviderError:
    if isinstance(error, ProviderError):
        return error
    if isinstance(error, ValueError):
        # Validation errors can contain arbitrary model text, including HTTP codes.
        return ProviderError("invalid_response")
    response = getattr(error, "response", None)
    status = getattr(error, "status_code", None) or getattr(response, "status_code", None)
    text = f"{type(error).__name__} {error}".lower()
    if status is None:
        # A token count such as "Used 401" is not an HTTP status.
        match = re.search(
            r'(?:^|error code:\s*|status(?:_code)?[":= ]+|code[":= ]+|(?:http|groq|gemini)\s+)'
            r'(400|401|403|408|429|500|502|503|504)\b', str(error).lower(),
        )
        if match:
            status = int(match[1])
    if status in (401, 403) or "invalid_api_key" in text or "api_key_invalid" in text:
        return ProviderError("authentication")
    if status == 429 or any(term in text for term in (
        "ratelimit", "rate limit", "rate_limit_exceeded", "resource_exhausted", "quota exceeded",
    )):
        daily = any(term in text for term in ("per day", "daily", "perday", "(rpd)", "(tpd)"))
        return ProviderError("daily_quota" if daily else "rate_limit", _provider_retry_delay(error))
    transient = (
        "timeout", "timed out", "temporarily unavailable", "connection error",
        "connecterror", "apiconnectionerror", "503 unavailable",
    )
    if (status in (408, 500, 502, 503, 504)
            or isinstance(error, (TimeoutError, ConnectionError))
            or any(term in text for term in transient)):
        return ProviderError("unavailable", _provider_retry_delay(error))
    return ProviderError("provider_error")


def is_transient_error(error: Exception) -> bool:
    return not isinstance(error, ProviderBlocked) and classify_error(error).reason in {
        "rate_limit", "unavailable",
    }


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    initial_delay_seconds: float = 0.25,
    on_retry: Callable[[float], None] | None = None,
) -> T:
    """Bound interactive retries. Long cooldowns belong to the benchmark scheduler."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    delay = initial_delay_seconds
    for attempt in range(max_attempts):
        try:
            return await operation()
        except Exception as error:
            failure = classify_error(error)
            wait = max(delay, failure.retry_after or 0)
            if (attempt + 1 == max_attempts or not is_transient_error(failure)
                    or wait > MAX_RETRY_WAIT):
                raise
            if on_retry:
                on_retry(wait + 0.1)
            await asyncio.sleep(wait + 0.1)
            delay *= 2
    raise AssertionError("unreachable")
