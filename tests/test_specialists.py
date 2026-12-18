import asyncio

from app.agents.specialists import run_specialists_parallel
from app.models.schemas import SpecialistFinding, SpecialistReview


def finding(title: str) -> SpecialistFinding:
    return SpecialistFinding(
        file="app.py",
        line_start=1,
        line_end=1,
        category="bug",
        severity="medium",
        confidence=0.8,
        title=title,
        explanation="Concrete issue.",
        evidence="danger()",
    )


def test_specialists_run_in_parallel_and_one_failure_does_not_stop_others() -> None:
    async def security() -> SpecialistReview:
        return SpecialistReview(findings=[finding("security")])

    async def bug() -> SpecialistReview:
        raise RuntimeError("model unavailable")

    async def test() -> SpecialistReview:
        return SpecialistReview(findings=[finding("test")])

    findings, failed = asyncio.run(
        run_specialists_parallel(
            [security, bug, test],
            concurrency=2,
        )
    )

    assert [item.title for item in findings] == ["security", "test"]
    assert failed == ["bug"]
