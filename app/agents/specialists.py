import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from app.models.schemas import Finding, SpecialistReview


async def run_specialists_parallel(
    reviews: list[Callable[[], Awaitable[SpecialistReview]]],
    *,
    concurrency: int,
) -> tuple[list[Finding], list[str]]:
    """Run specialist calls concurrently and preserve failures by role."""

    semaphore = asyncio.Semaphore(concurrency)

    async def guarded(
        role: str,
        call: Callable[[], Awaitable[SpecialistReview]],
    ) -> tuple[str, SpecialistReview | None, str | None]:
        async with semaphore:
            try:
                result = await call()
                return role, result, None
            except Exception as exc:
                return role, None, f"{type(exc).__name__}: {exc}"

    # Use stable role labels for failures.
    labeled = [
        ("security", reviews[0]),
        ("bug", reviews[1]),
        ("test", reviews[2]),
    ] if len(reviews) == 3 else [
        (f"specialist-{index}", call)
        for index, call in enumerate(reviews)
    ]

    outcomes = await asyncio.gather(
        *(guarded(role, call) for role, call in labeled)
    )

    findings: list[Finding] = []
    failed: list[str] = []
    for role, result, error in outcomes:
        if error is not None:
            failed.append(role)
        elif result is not None:
            findings.extend(result.findings)
    return findings, failed
