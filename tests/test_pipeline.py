import asyncio

import pytest

from app.agents import pipeline
from app.config import Settings
from app.ingestion.chunker import ReviewChunk
from app.ingestion.diff_parser import DiffFile, DiffHunk
from app.models.schemas import (
    AgentUsage,
    Finding,
    LeadReview,
    SpecialistFinding,
    SpecialistReview,
)
from app.storage.db import ReviewStorage


def test_pipeline_continues_when_one_specialist_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def security(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[SpecialistFinding(
            file="app.py",
            line_start=1,
            line_end=1,
            category="security",
            severity="high",
            confidence=0.9,
            title="SQL injection",
            explanation="Unsafe query.",
            evidence="danger()",
        )], usage=AgentUsage(input_tokens=100, output_tokens=20, cost=0.01))

    async def bug(*args: object, **kwargs: object) -> SpecialistReview:
        raise RuntimeError("temporarily unavailable")

    async def test(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(usage=AgentUsage(
            input_tokens=110,
            output_tokens=10,
            cost=0.02,
        ))

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert findings and findings[0]["title"] == "SQL injection"
        return LeadReview(
            findings=[Finding(**findings[0])],
            summary="One issue found.",
            usage=AgentUsage(input_tokens=200, output_tokens=40, cost=0.03),
        )

    monkeypatch.setattr(pipeline, "review_security", security)
    monkeypatch.setattr(pipeline, "review_bug", bug)
    monkeypatch.setattr(pipeline, "review_test", test)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("app.py", "modified", "app.py", (
        DiffHunk(1, 1, 1, 1, ("+danger()",)),
    ))]
    chunk = ReviewChunk("app.py", 1, 1, "+danger()")
    settings = Settings(
        groq_api_key="test",
        google_api_key="test",
        concurrency=2,
    )
    storage = ReviewStorage("sqlite:///:memory:")

    progress: list[str] = []
    result = asyncio.run(pipeline.run_review(
        "+danger()",
        files,
        [chunk],
        settings=settings,
        storage=storage,
        progress_callback=progress.append,
    ))

    assert len(result.findings) == 1
    assert result.reviewers_failed == ["bug"]
    assert result.unsupported_findings_filtered == 0
    assert result.review_id is not None
    assert storage.get_review(result.review_id).result == result
    assert result.tokens_in is None
    assert result.estimated_cost is None
    assert "Merging findings" in progress
    storage.close()


def test_pipeline_sums_metrics_when_all_calls_succeed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def specialist(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(usage=AgentUsage(
            input_tokens=10,
            output_tokens=5,
            cost=0.1,
        ))

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        return LeadReview(
            findings=[],
            summary="No findings.",
            usage=AgentUsage(input_tokens=20, output_tokens=10, cost=0.2),
        )

    monkeypatch.setattr(pipeline, "review_security", specialist)
    monkeypatch.setattr(pipeline, "review_bug", specialist)
    monkeypatch.setattr(pipeline, "review_test", specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("app.py", "modified", "app.py", (
        DiffHunk(1, 1, 1, 1, ("+code",)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "+code",
        files,
        [ReviewChunk("app.py", 1, 1, "+code")],
        settings=Settings(concurrency=3),
        storage=storage,
    ))

    assert result.tokens_in == 50
    assert result.tokens_out == 25
    assert result.estimated_cost == pytest.approx(0.5)
    storage.close()


def test_pipeline_retries_lead_after_transient_gemini_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("503 UNAVAILABLE: high demand")
        return LeadReview(findings=[], summary="No findings.")

    monkeypatch.setattr(pipeline, "merge_findings", lead)
    storage = ReviewStorage("sqlite:///:memory:")
    files = [DiffFile("app.py", "modified", "app.py", ())]

    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [],
        settings=Settings(google_api_key="test", lead_model="test-model"),
        storage=storage,
    ))

    assert attempts == 2
    assert result.summary == "No findings."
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

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        return LeadReview(findings=[], summary="No findings.")

    monkeypatch.setattr(pipeline, "review_security", specialist)
    monkeypatch.setattr(pipeline, "review_bug", specialist)
    monkeypatch.setattr(pipeline, "review_test", specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("app.py", "modified", "app.py", ())]
    chunks = [
        ReviewChunk("app.py", index, index, f"+line {index}")
        for index in range(1, 4)
    ]
    storage = ReviewStorage("sqlite:///:memory:")
    asyncio.run(pipeline.run_review(
        "",
        files,
        chunks,
        settings=Settings(concurrency=2),
        storage=storage,
    ))

    assert peak_calls == 2
    storage.close()


def test_pipeline_rejects_findings_without_matching_diff_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def security(*args: object, **kwargs: object) -> SpecialistReview:
        return SpecialistReview(findings=[SpecialistFinding(
            file="other.py",
            line_start=1,
            line_end=1,
            category="security",
            severity="high",
            confidence=0.9,
            title="Invented issue",
            explanation="Not present in the changed code.",
            evidence="not in diff",
        )])

    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert findings == []
        return LeadReview(findings=[], summary="No supported findings.")

    monkeypatch.setattr(pipeline, "review_security", security)
    monkeypatch.setattr(pipeline, "review_bug", empty_specialist)
    monkeypatch.setattr(pipeline, "review_test", empty_specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("app.py", "modified", "app.py", (
        DiffHunk(1, 1, 1, 1, ("+danger()",)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "+danger()",
        files,
        [ReviewChunk("app.py", 1, 1, "+danger()")],
        settings=Settings(concurrency=3),
        storage=storage,
    ))

    assert result.findings == []
    assert result.reviewers_failed == []
    assert result.specialist_findings_raw_count == 1
    assert result.unsupported_findings_filtered == 1
    storage.close()


def test_pipeline_filters_test_absence_claims_without_repository_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def test(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview(findings=[SpecialistFinding(
            file="app.py",
            line_start=1,
            line_end=1,
            category="test",
            severity="medium",
            confidence=0.9,
            title="Missing test coverage for changed behavior",
            explanation="No test covers the new branch.",
            evidence="if enabled:",
        )])

    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert findings == []
        return LeadReview(findings=[], summary="No supported findings.")

    monkeypatch.setattr(pipeline, "review_security", empty_specialist)
    monkeypatch.setattr(pipeline, "review_bug", empty_specialist)
    monkeypatch.setattr(pipeline, "review_test", test)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("app.py", "modified", "app.py", (
        DiffHunk(1, 1, 1, 1, ("+if enabled:",)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [ReviewChunk("app.py", 1, 1, "+if enabled:")],
        settings=Settings(concurrency=3),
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

    async def bug(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        context = kwargs["review_context"]
        assert isinstance(context, str)
        received_context.append(context)
        return SpecialistReview(findings=[SpecialistFinding(
            file="src/run.js",
            line_start=3,
            line_end=3,
            category="bug",
            severity="high",
            confidence=0.9,
            title="Undefined name",
            explanation="missingThing is not defined in the complete file.",
            evidence="return missingThing();",
        )])

    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert len(findings) == 1
        return LeadReview(
            findings=[Finding(**findings[0])],
            summary="The changed code references a name absent from its file.",
        )

    monkeypatch.setattr(pipeline, "review_security", empty_specialist)
    monkeypatch.setattr(pipeline, "review_bug", bug)
    monkeypatch.setattr(pipeline, "review_test", empty_specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("src/run.js", "modified", "src/run.js", (
        DiffHunk(1, 0, 3, 1, (diff_line,)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [ReviewChunk("src/run.js", 3, 3, diff_line)],
        settings=Settings(concurrency=3),
        repository_context={"src/run.js": source},
        storage=storage,
    ))

    assert len(result.findings) == 1
    assert result.unsupported_findings_filtered == 0
    assert result.repository_context_files == ["src/run.js"]
    assert len(received_context) == 1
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
        return SpecialistReview(findings=[SpecialistFinding(
            file="tests/test_decoders.py",
            line_start=1,
            line_end=1,
            category="bug",
            severity="high",
            confidence=1.0,
            title=title,
            explanation=explanation,
            evidence=source,
        )])

    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert findings == []
        return LeadReview(findings=[], summary="No supported findings.")

    monkeypatch.setattr(pipeline, "review_security", empty_specialist)
    monkeypatch.setattr(pipeline, "review_bug", bug)
    monkeypatch.setattr(pipeline, "review_test", empty_specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [DiffFile("tests/test_decoders.py", "modified", "tests/test_decoders.py", (
        DiffHunk(1, 1, 1, 1, (f"+{source}",)),
    ))]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        [ReviewChunk("tests/test_decoders.py", 1, 1, f"+{source}")],
        settings=Settings(concurrency=3),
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
    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def test(
        diff_text: str,
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        context = kwargs["review_context"]
        assert isinstance(context, str)
        assert "tests/test_app.py" in context
        assert "+assert result == 1" in context
        if "File path: app.py" not in diff_text:
            return SpecialistReview()
        return SpecialistReview(findings=[SpecialistFinding(
            file="tests/test_app.py",
            line_start=1,
            line_end=1,
            category="test",
            severity="medium",
            confidence=0.8,
            title="Assertion does not cover new behavior",
            explanation="The test still asserts the old result.",
            evidence="assert result == 1",
        )])

    async def lead(findings: list[dict], *args: object, **kwargs: object) -> LeadReview:
        assert any(item["file"] == "tests/test_app.py" for item in findings)
        candidate = next(item for item in findings if item["file"] == "tests/test_app.py")
        return LeadReview(
            findings=[Finding(**candidate)],
            summary="The changed test assertion is supported by its diff.",
        )

    monkeypatch.setattr(pipeline, "review_security", empty_specialist)
    monkeypatch.setattr(pipeline, "review_bug", empty_specialist)
    monkeypatch.setattr(pipeline, "review_test", test)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    files = [
        DiffFile("app.py", "modified", "app.py", (
            DiffHunk(1, 1, 1, 1, ("+return 2",)),
        )),
        DiffFile("tests/test_app.py", "modified", "tests/test_app.py", (
            DiffHunk(1, 1, 1, 1, ("+assert result == 1",)),
        )),
    ]
    chunks = [
        ReviewChunk("app.py", 1, 1, "+return 2"),
        ReviewChunk("tests/test_app.py", 1, 1, "+assert result == 1"),
    ]
    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        files,
        chunks,
        settings=Settings(concurrency=3),
        storage=storage,
    ))

    assert len(result.findings) == 1
    assert result.findings[0].file == "tests/test_app.py"
    storage.close()


def test_pipeline_discards_lead_only_findings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def empty_specialist(
        *args: object,
        **kwargs: object,
    ) -> SpecialistReview:
        return SpecialistReview()

    async def lead(*args: object, **kwargs: object) -> LeadReview:
        return LeadReview(
            findings=[Finding(
                file="app.py",
                line_start=1,
                line_end=1,
                category="bug",
                severity="high",
                confidence=0.9,
                title="Lead hallucination",
                explanation="No specialist found this issue.",
            )],
            summary="Unsupported issue.",
        )

    monkeypatch.setattr(pipeline, "review_security", empty_specialist)
    monkeypatch.setattr(pipeline, "review_bug", empty_specialist)
    monkeypatch.setattr(pipeline, "review_test", empty_specialist)
    monkeypatch.setattr(pipeline, "merge_findings", lead)

    storage = ReviewStorage("sqlite:///:memory:")
    result = asyncio.run(pipeline.run_review(
        "",
        [DiffFile("app.py", "modified", "app.py", ())],
        [],
        settings=Settings(concurrency=3),
        storage=storage,
    ))

    assert result.findings == []
    assert result.reviewers_failed == []
    assert result.unsupported_findings_filtered == 1
    storage.close()
