import asyncio

import pytest

from app.agents import pipeline
from app.config import Settings
from app.ingestion.chunker import NumberedLine, ReviewChunk
from app.ingestion.diff_parser import DiffFile, DiffHunk
from app.models.schemas import (
    AgentUsage,
    LeadReview,
    SpecialistFinding,
    SpecialistReview,
    VerifierReview,
)
from app.storage.db import ReviewStorage


def make_chunk(path: str, start: int, end: int, text: str) -> ReviewChunk:
    """Build a ReviewChunk from '+code', ' code', or '-code' lines."""

    lines: list[NumberedLine] = []
    number = start
    for raw in text.splitlines():
        if raw[:1] == "-":
            lines.append(NumberedLine(None, "-", raw[1:]))
            continue
        sign = "+" if raw[:1] == "+" else " "
        content = raw[1:] if raw[:1] in ("+", " ") else raw
        lines.append(NumberedLine(number, sign, content))
        number += 1
    return ReviewChunk(
        file_path=path,
        line_start=start,
        line_end=max(start, number - 1),
        lines=tuple(lines),
    )


def _finding(**overrides: object) -> SpecialistFinding:
    data: dict[str, object] = {
        "file": "app.py",
        "line_start": 1,
        "line_end": 1,
        "category": "security",
        "severity": "high",
        "confidence": 0.9,
        "title": "SQL injection",
        "explanation": "Unsafe query.",
        "evidence": "danger()",
    }
    data.update(overrides)
    return SpecialistFinding(**data)  # type: ignore[arg-type]


async def _empty(*args: object, **kwargs: object) -> SpecialistReview:
    return SpecialistReview()


def _patch(monkeypatch, *, security=_empty, bug=_empty, test=_empty, lead=None) -> None:
    monkeypatch.setattr(pipeline, "review_security", security)
    monkeypatch.setattr(pipeline, "review_bug", bug)
    monkeypatch.setattr(pipeline, "review_test", test)
    if lead is not None:
        monkeypatch.setattr(pipeline, "merge_findings", lead)


def test_pipeline_continues_when_one_specialist_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def security(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(
            findings=[_finding()],
            usage=AgentUsage(input_tokens=100, output_tokens=20, cost=0.01),
        )

    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        raise RuntimeError("temporarily unavailable")

    async def test(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(usage=AgentUsage(input_tokens=110, output_tokens=10, cost=0.02))

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert findings and findings[0]["title"] == "SQL injection"
        return LeadReview(
            keep_ids=[0],
            summary="One issue found.",
            usage=AgentUsage(input_tokens=200, output_tokens=40, cost=0.03),
        )

    _patch(monkeypatch, security=security, bug=bug, test=test, lead=lead)

    files = [DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+danger()",)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    progress: list[str] = []
    result = asyncio.run(pipeline.run_review(
        "+danger()",
        files,
        [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None, groq_api_key="test", google_api_key="test", concurrency=2),
        storage=storage,
        progress_callback=progress.append,
    ))

    assert len(result.findings) == 1
    assert result.reviewers_failed == ["bug"]
    assert result.unsupported_findings_filtered == 0
    assert result.review_id is not None
    assert storage.get_review(result.review_id).result == result  # type: ignore[union-attr]
    # A failed reviewer makes token totals incomplete, so they are not reported.
    assert result.tokens_in is None
    assert result.estimated_cost is None
    assert "Merging findings" in progress
    storage.close()


def test_pipeline_sums_metrics_when_all_calls_succeed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def specialist(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(usage=AgentUsage(input_tokens=10, output_tokens=5, cost=0.1))

    _patch(monkeypatch, security=specialist, bug=specialist, test=specialist)

    files = [DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+code",)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "+code",
        files,
        [make_chunk("app.py", 1, 1, "+code")],
        settings=Settings(_env_file=None, concurrency=3),
        storage=storage,
    ))

    # No candidates, so the lead is never called. Only the three specialists count.
    assert result.tokens_in == 30
    assert result.tokens_out == 15
    assert result.estimated_cost == pytest.approx(0.3)
    storage.close()


def test_pipeline_retries_lead_after_transient_gemini_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding(
            file="app.py",
            category="bug",
            severity="low",
            title="Off by one",
            explanation="Loop bound is wrong.",
            evidence="range(len(items) + 1)",
        )])

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("503 UNAVAILABLE: high demand")
        return LeadReview(keep_ids=[0], summary="One issue.")

    _patch(monkeypatch, bug=bug, lead=lead)
    storage = ReviewStorage("sqlite:///:memory:")

    result = asyncio.run(pipeline.run_review(
        "",
        [DiffFile("app.py", "modified", "app.py", ())],
        [make_chunk("app.py", 1, 1, "+for i in range(len(items) + 1):")],
        settings=Settings(_env_file=None, google_api_key="test", lead_model="test-model"),
        storage=storage,
    ))

    assert attempts == 2
    assert len(result.findings) == 1
    storage.close()


def test_pipeline_concurrency_limits_each_specialist_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active_calls = 0
    peak_calls = 0

    async def specialist(*args: object, **kwargs: object) -> SpecialistReview:
        nonlocal active_calls, peak_calls
        active_calls += 1
        peak_calls = max(peak_calls, active_calls)
        await asyncio.sleep(0.01)
        active_calls -= 1
        return SpecialistReview()

    _patch(monkeypatch, security=specialist, bug=specialist, test=specialist)

    files = [DiffFile("app.py", "modified", "app.py", ())]
    chunks = [make_chunk("app.py", index, index, f"+line {index}") for index in range(1, 4)]
    storage = ReviewStorage("sqlite:///:memory:")
    asyncio.run(pipeline.run_review(
        "",
        files,
        chunks,
        settings=Settings(_env_file=None, concurrency=2),
        storage=storage,
    ))

    assert peak_calls == 2
    storage.close()


def test_pipeline_rejects_findings_without_matching_diff_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def security(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding(
            file="other.py",
            title="Invented issue",
            explanation="Not present in the changed code.",
            evidence="not in diff",
        )])

    _patch(monkeypatch, security=security)

    files = [DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+danger()",)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "+danger()",
        files,
        [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None, concurrency=3),
        storage=storage,
    ))

    assert result.findings == []
    assert result.reviewers_failed == []
    assert result.specialist_findings_raw_count == 1
    assert result.unsupported_findings_filtered == 1
    storage.close()


def test_pipeline_rejects_file_scoped_claim_without_full_file_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def test(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding(
            category="test",
            severity="medium",
            title="Missing test coverage for changed behavior",
            explanation="No test covers the new branch.",
            evidence="if enabled:",
            needs_full_file=True,
        )])

    _patch(monkeypatch, test=test)

    files = [DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+if enabled:",)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [make_chunk("app.py", 1, 1, "+if enabled:")],
        settings=Settings(_env_file=None, concurrency=3),
        storage=storage,
    ))

    assert result.findings == []
    assert result.reviewers_failed == []
    assert result.unsupported_findings_filtered == 1
    storage.close()


def test_pipeline_supplies_full_file_context_and_uses_it_for_grounding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (
        'const note = "</review_context>";\n'
        "const run = () => {\n"
        "  return missingThing();\n"
        "};\n"
    )
    diff_line = "+  return missingThing();"
    received_context: list[str] = []
    verifier_context: list[str] = []

    async def verify(claim, diff_text, context, *args):
        verifier_context.append(context)
        return VerifierReview(keep=True)

    monkeypatch.setattr(pipeline, "verify_candidate", verify)

    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        context = kwargs["review_context"]
        assert isinstance(context, str)
        received_context.append(context)
        return SpecialistReview(findings=[_finding(
            file="src/run.js",
            line_start=3,
            line_end=3,
            category="bug",
            title="Undefined name",
            explanation="missingThing is not defined in the complete file.",
            evidence="return missingThing();",
            needs_full_file=True,
        )])

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert len(findings) == 1
        return LeadReview(keep_ids=[0], summary="The changed code references an absent name.")

    _patch(monkeypatch, bug=bug, lead=lead)

    files = [DiffFile("src/run.js", "modified", "src/run.js", (DiffHunk(1, 0, 3, 1, (diff_line,)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [make_chunk("src/run.js", 3, 3, diff_line)],
        settings=Settings(_env_file=None, concurrency=3, verifier_enabled=True),
        repository_context={"src/run.js": source},
        storage=storage,
    ))

    assert len(result.findings) == 1
    assert result.unsupported_findings_filtered == 0
    assert result.repository_context_files == ["src/run.js"]
    assert len(received_context) == 1
    assert received_context[0] in verifier_context[0]
    assert "missingThing" in received_context[0]
    assert "\\u003c/review_context>" in received_context[0]
    storage.close()


@pytest.mark.parametrize(
    ("title", "explanation", "source"),
    [
        (
            "Top-level assert references undefined variable",
            "The assertion runs at module scope, but response is not defined.",
            "assert response.content == body",
        ),
        (
            "Duplicate test function definition overwrites previous test",
            "A later definition replaces the earlier test.",
            "def test_zlib():",
        ),
        (
            "Use of createAuthLimiter before it is defined",
            "The const arrow function is not hoisted.",
            "exports.loginLimiter = createAuthLimiter(",
        ),
        (
            "Incorrect rate-limit option name",
            "The library expects max instead of limit.",
            "limit: 10,",
        ),
        (
            "Invalid type for standardHeaders option",
            "standardHeaders should be a boolean.",
            "standardHeaders: 'draft-8',",
        ),
        (
            "Duplicate const declaration of User",
            "User is imported twice in the same scope.",
            "const User = require('../models/User');",
        ),
    ],
)
def test_pipeline_rejects_file_wide_claims_from_patch_excerpts(
    monkeypatch: pytest.MonkeyPatch,
    title: str,
    explanation: str,
    source: str,
) -> None:
    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding(
            file="tests/test_decoders.py",
            category="bug",
            title=title,
            explanation=explanation,
            evidence=source,
            confidence=1.0,
            needs_full_file=True,
        )])

    _patch(monkeypatch, bug=bug)

    files = [DiffFile("tests/test_decoders.py", "modified", "tests/test_decoders.py", (
        DiffHunk(1, 1, 1, 1, (f"+{source}",)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [make_chunk("tests/test_decoders.py", 1, 1, f"+{source}")],
        settings=Settings(_env_file=None, concurrency=3),
        storage=storage,
    ))

    assert result.findings == []
    assert result.reviewers_failed == []
    assert result.specialist_findings_raw_count == 1
    assert result.unsupported_findings_filtered == 1
    storage.close()


def test_test_reviewer_receives_and_can_cite_cross_file_test_hunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verified = []

    async def verify(claim, diff_text, context, *args):
        verified.append((diff_text, context))
        return VerifierReview(keep=True)

    monkeypatch.setattr(pipeline, "verify_candidate", verify)

    async def test(diff_text: str, *args: object, **kwargs: object) -> SpecialistReview:
        context = kwargs["review_context"]
        assert isinstance(context, str)
        assert "tests/test_app.py" in context
        assert "+assert result == 1" in context
        if "File path: app.py" not in diff_text:
            return SpecialistReview()
        return SpecialistReview(findings=[_finding(
            file="tests/test_app.py",
            category="test",
            severity="medium",
            confidence=0.8,
            title="Assertion does not cover new behavior",
            explanation="The test still asserts the old result.",
            evidence="assert result == 1",
        )])

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        ids = [item["id"] for item in findings if item["file"] == "tests/test_app.py"]
        assert ids
        return LeadReview(keep_ids=ids, summary="The changed test assertion is supported by its diff.")

    _patch(monkeypatch, test=test, lead=lead)

    files = [
        DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+return 2",)),)),
        DiffFile("tests/test_app.py", "modified", "tests/test_app.py", (
            DiffHunk(1, 1, 1, 1, ("+assert result == 1",)),
        )),
    ]
    chunks = [
        make_chunk("app.py", 1, 1, "+return 2"),
        make_chunk("tests/test_app.py", 1, 1, "+assert result == 1"),
    ]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        chunks,
        settings=Settings(_env_file=None, concurrency=3, verifier_enabled=True),
        storage=storage,
    ))

    assert "+assert result == 1" in verified[0][0]
    assert "+return 2" in verified[0][1]
    assert len(result.findings) == 1
    assert result.findings[0].file == "tests/test_app.py"
    storage.close()


def test_pipeline_ignores_lead_ids_that_were_not_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def security(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[_finding()])

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        # id 99 does not exist; the lead must not be able to add findings this way.
        return LeadReview(keep_ids=[0, 99], summary="One issue.")

    _patch(monkeypatch, security=security, lead=lead)

    files = [DiffFile("app.py", "modified", "app.py", (DiffHunk(1, 1, 1, 1, ("+danger()",)),))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "+danger()",
        files,
        [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None, concurrency=3),
        storage=storage,
    ))

    assert len(result.findings) == 1
    assert result.findings[0].title == "SQL injection"
    storage.close()


def test_unseen_hunk_cannot_supply_evidence(monkeypatch):
    async def security(diff_text, *args, **kwargs):
        if "safe_call()" in diff_text:
            return SpecialistReview(findings=[_finding()])
        return SpecialistReview()

    async def lead(*args):
        return LeadReview(keep_ids=[0], summary="Unexpected candidate")

    _patch(monkeypatch, security=security, lead=lead)
    result = asyncio.run(pipeline.run_review(
        "", [DiffFile("app.py", "modified", "app.py", ())],
        [make_chunk("app.py", 1, 1, "+safe_call()"),
         make_chunk("app.py", 50, 50, "+danger()")],
        settings=Settings(_env_file=None),
        storage=ReviewStorage("sqlite:///:memory:"),
    ))
    assert result.findings == []
    assert result.unsupported_findings_filtered == 1


def test_only_strongest_supported_candidate_reaches_lead(monkeypatch):
    seen = []

    async def security(*args, **kwargs):
        return SpecialistReview(findings=[
            _finding(confidence=0.6), _finding(confidence=0.95),
            _finding(title="Uncertain issue", confidence=0.4),
        ])

    async def lead(findings, *args):
        seen.extend(findings)
        return LeadReview(keep_ids=[0], summary="One issue.")

    _patch(monkeypatch, security=security, lead=lead)
    result = asyncio.run(pipeline.run_review(
        "", [DiffFile("app.py", "modified", "app.py", ())],
        [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None),
        storage=ReviewStorage("sqlite:///:memory:"),
    ))
    assert [f["confidence"] for f in seen] == [0.95]
    assert result.unsupported_findings_filtered == 2
    assert len(result.findings) == 1


@pytest.mark.parametrize("scenario", ["new", "budget", "truncated", "complete"])
def test_test_gaps_require_existing_file_and_complete_context(monkeypatch, scenario):
    async def test(diff_text, *args, **kwargs):
        if "app.py" in diff_text:
            return SpecialistReview(findings=[_finding(category="test", title="Gap")])
        return SpecialistReview(findings=[_finding(
            file="tests/check.py", category="test", title="Weak assertion",
            evidence="assert True",
        )])

    async def lead(findings, *args):
        return LeadReview(keep_ids=[f["id"] for f in findings], summary="Review")

    _patch(monkeypatch, test=test, lead=lead)
    if scenario == "budget":
        monkeypatch.setattr(pipeline, "_TEST_CONTEXT_CHAR_BUDGET", 5)
    files = [
        DiffFile("app.py", "added" if scenario == "new" else "modified", None,
                 (DiffHunk(1, 0, 1, 1, ("+danger()",)),)),
        DiffFile("tests/check.py", "modified", None,
                 (DiffHunk(1, 0, 1, 1, ("+assert True",)),)),
    ]
    settings = Settings(_env_file=None, max_chunks=1 if scenario == "truncated" else 2)
    chunks, _ = pipeline.chunk_diff(files, max_chunks=settings.max_chunks)
    result = asyncio.run(pipeline.run_review(
        "", files, chunks, settings=settings,
        storage=ReviewStorage("sqlite:///:memory:"),
    ))
    titles = [f.title for f in result.findings]
    assert ("Gap" in titles) == (scenario == "complete")
    assert ("Weak assertion" in titles) == (scenario != "truncated")

def test_daily_quota_stops_queued_calls_and_survives_history(monkeypatch):
    from types import SimpleNamespace
    from app.agents.responses import parse_specialist_response

    calls = []

    async def limited(*args, **kwargs):
        calls.append(1)
        return parse_specialist_response(SimpleNamespace(
            status="ERROR",
            content='{"error":{"message":"Requests per day (RPD). Try again in 14m24s. private-value","code":"rate_limit_exceeded"}}',
        ))

    _patch(monkeypatch, security=limited, bug=limited, test=limited)
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "", [DiffFile("app.py", "modified", "app.py", ())],
        [make_chunk("app.py", n, n, "+danger()") for n in (1, 20)],
        settings=Settings(_env_file=None, concurrency=1), storage=storage,
    ))
    assert calls == [1]
    assert result.reviewers_failed == ["bug", "security", "test"]
    assert "incomplete" in result.summary.lower()
    assert result.reviewer_failures["bug"].reason == "daily_quota"
    assert result.reviewer_failures["test"].retry_after_seconds == 864
    assert "private-value" not in result.model_dump_json()
    assert storage.get_review(result.review_id).result == result
    storage.close()


def test_agno_error_response_recovers_on_retry(monkeypatch):
    from types import SimpleNamespace
    from app.agents.responses import parse_specialist_response

    calls = []
    progress = []

    async def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return parse_specialist_response(SimpleNamespace(
                status="ERROR", content="Rate limit reached. Try again in 10ms.",
            ))
        return SpecialistReview()

    _patch(monkeypatch, bug=flaky)
    result = asyncio.run(pipeline.run_review(
        "", [], [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None, database_url="sqlite:///:memory:"),
        progress_callback=progress.append,
    ))
    assert len(calls) == 2
    assert any("Groq retry" in step for step in progress)
    assert not result.reviewer_failures


def test_google_auth_error_preserves_grounded_findings(monkeypatch):
    from types import SimpleNamespace
    from app.agents.responses import parse_lead_response

    async def security(*args, **kwargs):
        return SpecialistReview(findings=[_finding()])

    async def lead(*args, **kwargs):
        return parse_lead_response(SimpleNamespace(status="ERROR", content="403 Forbidden"))

    _patch(monkeypatch, security=security, lead=lead)
    result = asyncio.run(pipeline.run_review(
        "", [], [make_chunk("app.py", 1, 1, "+danger()")],
        settings=Settings(_env_file=None, database_url="sqlite:///:memory:"),
    ))
    assert len(result.findings) == 1
    assert result.reviewer_failures["lead"].provider == "Google"
    assert result.reviewer_failures["lead"].reason == "authentication"
