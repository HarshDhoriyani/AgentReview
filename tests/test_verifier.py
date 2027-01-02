import asyncio

import pytest

from app.agents import pipeline
from app.agents.lead_agent import create_lead_agent
from app.agents.responses import parse_verifier_response
from app.config import Settings
from app.ingestion.chunker import NumberedLine, ReviewChunk
from app.ingestion.diff_parser import DiffFile
from app.models.schemas import (
    LeadReview,
    SpecialistFinding,
    SpecialistReview,
    VerifierReview,
    VerifierVerdict,
)
from app.storage.db import ReviewStorage


class _Response:
    def __init__(self, content: object) -> None:
        self.content = content
        self.metrics = None


def test_verifier_parses_yes_and_no_verdicts() -> None:
    yes = parse_verifier_response(_Response(VerifierVerdict(verdict="yes", reason="Diff adds it.")))
    no = parse_verifier_response(_Response({"verdict": "no", "reason": "Generic advice."}))

    assert yes.keep is True
    assert no.keep is False


def test_verifier_rejects_invalid_output() -> None:
    with pytest.raises(ValueError):
        parse_verifier_response(_Response("not structured"))


def _chunk() -> ReviewChunk:
    return ReviewChunk("app.py", 1, 1, (NumberedLine(1, "+", "return 2"),))


def _finding() -> SpecialistFinding:
    return SpecialistFinding(
        file="app.py",
        line_start=1,
        line_end=1,
        category="bug",
        severity="high",
        confidence=0.9,
        title="Wrong value",
        explanation="Returns the wrong value.",
        evidence="return 2",
    )


async def _empty(*args: object, **kwargs: object) -> SpecialistReview:
    return SpecialistReview()


def _run(monkeypatch: pytest.MonkeyPatch, settings: Settings, verify) -> tuple[list, object]:
    seen: list[dict] = []

    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding()])

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        seen.extend(findings)
        keep = [0] if findings else []
        return LeadReview(keep_ids=keep, summary="ok")

    monkeypatch.setattr(pipeline, "review_security", _empty)
    monkeypatch.setattr(pipeline, "review_bug", bug)
    monkeypatch.setattr(pipeline, "review_test", _empty)
    monkeypatch.setattr(pipeline, "merge_findings", lead)
    monkeypatch.setattr(pipeline, "verify_candidate", verify)

    result = asyncio.run(pipeline.run_review(
        "",
        [DiffFile("app.py", "modified", "app.py", ())],
        [_chunk()],
        settings=settings,
        storage=ReviewStorage("sqlite:///:memory:"),
    ))
    return seen, result


def test_verifier_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def verify(*args: object, **kwargs: object) -> VerifierReview:
        calls.append("called")
        return VerifierReview(keep=False)

    seen, result = _run(monkeypatch, Settings(_env_file=None, concurrency=3), verify)

    assert calls == []
    assert len(seen) == 1


def test_verifier_drops_rejected_candidates_before_the_lead(monkeypatch: pytest.MonkeyPatch) -> None:
    async def verify(*args: object, **kwargs: object) -> VerifierReview:
        return VerifierReview(keep=False, reason="Generic advice.")

    seen, result = _run(monkeypatch, Settings(_env_file=None, concurrency=3, verifier_enabled=True), verify)

    assert seen == []
    assert result.findings == []
    assert result.unsupported_findings_filtered == 1


def test_verifier_keeps_accepted_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    async def verify(*args: object, **kwargs: object) -> VerifierReview:
        return VerifierReview(keep=True, reason="Diff causes it.")

    seen, result = _run(monkeypatch, Settings(_env_file=None, concurrency=3, verifier_enabled=True), verify)

    assert len(seen) == 1
    assert len(result.findings) == 1


def test_verifier_failure_keeps_candidate_and_reports_it(monkeypatch: pytest.MonkeyPatch) -> None:
    async def verify(*args: object, **kwargs: object) -> VerifierReview:
        raise RuntimeError("verifier down")

    seen, result = _run(monkeypatch, Settings(_env_file=None, concurrency=3, verifier_enabled=True), verify)

    assert len(seen) == 1
    assert "verifier" in result.reviewers_failed


def test_verifier_quota_failure_still_allows_google_merge(monkeypatch):
    from types import SimpleNamespace

    async def verify(*args, **kwargs):
        return parse_verifier_response(SimpleNamespace(
            status="ERROR", content="429 Daily requests exceeded. Try again in 14m24s",
        ))

    seen, result = _run(monkeypatch, Settings(_env_file=None, verifier_enabled=True), verify)
    assert len(seen) == len(result.findings) == 1
    assert result.reviewers_failed == ["verifier"]
    assert result.reviewer_failures["verifier"].reason == "daily_quota"
    assert result.reviewer_failures["verifier"].retry_after_seconds == 864

