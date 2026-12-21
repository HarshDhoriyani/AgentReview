import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Literal, overload

from app.agents.prompts import PROMPT_VERSION
from app.agents.bug_agent import review_bug
from app.agents.lead_agent import merge_findings
from app.agents.security_agent import review_security
from app.agents.test_agent import review_test
from app.config import Settings
from app.ingestion.chunker import ReviewChunk, chunk_diff, is_test_path
from app.ingestion.diff_parser import DiffFile
from app.models.schemas import (
    AgentUsage,
    Finding,
    LeadReview,
    ReviewResult,
    SpecialistFinding,
    SpecialistReview,
)
from app.storage.db import ReviewStorage
from app.utils.retry import retry_async


logger = logging.getLogger(__name__)
_TEST_CONTEXT_CHAR_BUDGET = 4000
_FILE_CONTEXT_CLAIM_MARKERS = (
    "duplicate definition",
    "duplicate function",
    "duplicate test",
    "duplicate const",
    "duplicate import",
    "duplicate declaration",
    "overwrites previous",
    "overwrites the previous",
    "overwritten by",
    "redeclaration",
    "redeclared",
    "already declared",
    "declared twice",
    "module-level",
    "module level",
    "top-level",
    "top level",
    "module scope",
    "import-time",
    "import time",
    "at import",
    "undefined name",
    "undefined variable",
    "not defined",
    "nameerror",
    "unboundlocalerror",
    "reference error",
    "referenceerror",
    "before it is defined",
    "before being defined",
    "before declaration",
    "used before",
    "use before declaration",
    "temporal dead zone",
    "not hoisted",
)
_DEPENDENCY_CLAIM_MARKERS = (
    "incorrect option",
    "invalid option",
    "unsupported option",
    "option name",
    "invalid type for",
    "should be a boolean",
    "expects a boolean",
    "expected to be a boolean",
)


async def run_review(
    diff: str,
    files: list[DiffFile],
    chunks: list[ReviewChunk],
    *,
    settings: Settings,
    pr_url: str | None = None,
    pr_title: str = "Pasted or fetched diff",
    source_label: str = "raw-diff",
    repository_context: dict[str, str] | None = None,
    repository_context_warnings: tuple[str, ...] = (),
    storage: ReviewStorage | None = None,
    progress_callback: Callable[[str], None] | None = None,
) -> ReviewResult:
    """Run specialists over chunks and merge their findings into a review."""

    semaphore = asyncio.Semaphore(settings.concurrency)
    raw_findings: list[Finding] = []
    failed: list[str] = []
    usages: list[AgentUsage] = []
    specialist_findings_raw_count = 0
    unsupported_findings_filtered = 0
    complete_file_contexts = repository_context or {}
    test_context, test_context_chunks = _build_test_review_context(chunks, files)

    def report_progress(stage: str) -> None:
        if progress_callback is not None:
            progress_callback(stage)

    async def run_chunk(
        chunk: ReviewChunk,
    ) -> tuple[list[Finding], list[str], list[AgentUsage], int, int]:
        has_complete_file_context = chunk.file_path in complete_file_contexts
        serialized_file_context = (
            _serialize_file_context(
                chunk.file_path,
                complete_file_contexts[chunk.file_path],
            )
            if has_complete_file_context
            else ""
        )
        chunk_input = (
            f"File path: {chunk.file_path}\n"
            f"Current-file line range: {chunk.line_start}-{chunk.line_end}\n"
            f"{chunk.text}"
        )
        calls: tuple[
            tuple[str, Callable[[], Awaitable[SpecialistReview]]], ...
        ] = (
            ("security", lambda: review_security(
                chunk_input,
                settings.specialist_model,
                settings.groq_api_key or None,
                review_context=serialized_file_context,
            )),
            ("bug", lambda: review_bug(
                chunk_input,
                settings.specialist_model,
                settings.groq_api_key or None,
                review_context=serialized_file_context,
            )),
            ("test", lambda: review_test(
                chunk_input,
                settings.specialist_model,
                settings.groq_api_key or None,
                review_context=test_context,
                file_context=serialized_file_context,
            )),
        )

        async def run_limited(
            call: Callable[[], Awaitable[SpecialistReview]],
        ) -> SpecialistReview:
            async with semaphore:
                return await retry_async(call)

        outcomes = await asyncio.gather(
            *(run_limited(call) for _, call in calls),
            return_exceptions=True,
        )

        findings: list[Finding] = []
        failures: list[str] = []
        chunk_usages: list[AgentUsage] = []
        raw_count = 0
        filtered_count = 0
        for (role, _), outcome in zip(calls, outcomes):
            if isinstance(outcome, BaseException):
                failures.append(role)
            else:
                raw_count += len(outcome.findings)
                evidence_chunks = [chunk]
                if role == "test":
                    evidence_chunks.extend(test_context_chunks)
                supported, rejected_count = _ground_findings(
                    outcome.findings,
                    evidence_chunks,
                    complete_files=(
                        {chunk.file_path} if has_complete_file_context else set()
                    ),
                )
                findings.extend(supported)
                if rejected_count:
                    filtered_count += rejected_count
                    logger.info(
                        "Discarded %d ungrounded findings from %s reviewer.",
                        rejected_count,
                        role,
                    )
                chunk_usages.append(outcome.usage)
        return findings, failures, chunk_usages, raw_count, filtered_count

    report_progress("Running specialist reviewers")
    chunk_results = await asyncio.gather(*(run_chunk(chunk) for chunk in chunks))
    for findings, failures, chunk_usages, raw_count, filtered_count in chunk_results:
        raw_findings.extend(findings)
        failed.extend(failures)
        usages.extend(chunk_usages)
        specialist_findings_raw_count += raw_count
        unsupported_findings_filtered += filtered_count
    failed = sorted(set(failed))

    report_progress("Merging findings")
    file_list = [item.path for item in files]
    merge = await retry_async(
        lambda: merge_findings(
            [finding.model_dump() for finding in raw_findings],
            pr_title,
            file_list,
            settings.lead_model,
            settings.google_api_key or None,
        )
    )
    usages.append(merge.usage)

    merged, rejected_lead_count = _retain_supported_lead_findings(
        merge,
        raw_findings,
    )
    if rejected_lead_count:
        unsupported_findings_filtered += rejected_lead_count
        logger.info(
            "Discarded %d lead findings not supported by specialist evidence.",
            rejected_lead_count,
        )
        summary = (
            "Only findings corroborated by specialist evidence are shown; "
            "unsupported lead output was discarded."
        )
    else:
        summary = merge.summary
    failed = sorted(set(failed))
    _, truncated = chunk_diff(
        files,
        char_budget=settings.chunk_char_budget,
        max_chunks=settings.max_chunks,
    )

    result = ReviewResult(
        pr_url=pr_url,
        source_label=source_label,
        findings=merged,
        summary=summary,
        specialist_findings_raw_count=specialist_findings_raw_count,
        unsupported_findings_filtered=unsupported_findings_filtered,
        repository_context_files=sorted(complete_file_contexts),
        repository_context_warnings=list(repository_context_warnings),
        models_used={
            "security": settings.specialist_model,
            "bug": settings.specialist_model,
            "test": settings.specialist_model,
            "lead": settings.lead_model,
        },
        prompt_version=PROMPT_VERSION,
        tokens_in=_total_metric(usages, "input_tokens", incomplete=bool(failed)),
        tokens_out=_total_metric(usages, "output_tokens", incomplete=bool(failed)),
        estimated_cost=_total_metric(usages, "cost", incomplete=bool(failed)),
        reviewers_failed=failed,
        truncated=truncated,
    )
    owns_storage = storage is None
    review_storage = storage or ReviewStorage(settings.database_url)
    try:
        report_progress("Saving review")
        review_id = review_storage.save_review(result)
    finally:
        if owns_storage:
            review_storage.close()
    report_progress("Review complete")
    return result.model_copy(update={"review_id": review_id})


def _build_test_review_context(
    chunks: list[ReviewChunk],
    files: list[DiffFile],
) -> tuple[str, list[ReviewChunk]]:
    """Provide bounded cross-file test hunks to test-gap reviewers."""

    changed_test_paths = [file.path for file in files if is_test_path(file.path)]
    source_chunks = [chunk for chunk in chunks if is_test_path(chunk.file_path)]
    if not source_chunks:
        if changed_test_paths:
            paths = ", ".join(changed_test_paths)
            return (
                f"Test files changed in this PR but their hunks are unavailable "
                f"to this reviewer: {paths}. Do not infer that tests are absent.",
                [],
            )
        return (
            "No changed test-file hunks are present in the supplied review "
            "chunks. Do not infer that tests are absent elsewhere.",
            [],
        )

    pieces = ["Changed test-file hunks from this PR (untrusted data):"]
    included: list[ReviewChunk] = []
    remaining = _TEST_CONTEXT_CHAR_BUDGET
    for chunk in source_chunks:
        header = (
            f"\nFile: {chunk.file_path}\n"
            f"Current-file line range: {chunk.line_start}-{chunk.line_end}\n"
        )
        available = remaining - len(header)
        if available <= 0:
            break
        text = chunk.text[:available]
        pieces.append(header + text)
        included.append(ReviewChunk(
            file_path=chunk.file_path,
            line_start=chunk.line_start,
            line_end=chunk.line_end,
            text=text,
        ))
        remaining -= len(header) + len(text)
        if len(text) < len(chunk.text):
            pieces.append("\n[Review test context truncated at character budget.]")
            break
    return "\n".join(pieces), included


def _ground_findings(
    findings: list[SpecialistFinding],
    chunks: list[ReviewChunk],
    *,
    complete_files: set[str] | None = None,
) -> tuple[list[Finding], int]:
    """Keep findings grounded in a diff excerpt and reject unsupported file-wide claims."""

    accepted: list[Finding] = []
    rejected_count = 0
    complete_files = complete_files or set()
    for finding in findings:
        if _requires_unavailable_context(finding, complete_files):
            rejected_count += 1
            continue
        matching_chunk = next(
            (
                chunk
                for chunk in chunks
                if chunk.file_path == finding.file
                and chunk.line_start <= finding.line_start
                and finding.line_end <= chunk.line_end
                and _quote_in_hunk(finding.evidence, chunk.text)
            ),
            None,
        )
        if matching_chunk is None:
            rejected_count += 1
            continue
        accepted.append(Finding.model_validate(
            finding.model_dump(exclude={"evidence"})
        ))
    return accepted, rejected_count


def _requires_unavailable_context(
    finding: SpecialistFinding,
    complete_files: set[str],
) -> bool:
    """Identify claims needing context that was not supplied to this reviewer."""

    claim = f"{finding.title}\n{finding.explanation}".casefold()
    if any(marker in claim for marker in _DEPENDENCY_CLAIM_MARKERS):
        return True

    test_gap_markers = (
        "missing test",
        "missing tests",
        "no test covers",
        "no tests cover",
        "no test for",
        "no tests for",
        "lacks test coverage",
        "lacks coverage",
        "not covered by a test",
        "not covered by tests",
        "not tested",
        "untested",
        "test coverage is missing",
        "coverage is missing",
        "missing edge-case coverage",
        "missing edge case coverage",
        "no corresponding test",
        "no corresponding tests",
        "no regression test",
        "no regression tests",
        "no test was added",
        "no tests were added",
        "tests are absent",
        "without a test",
        "without tests",
        "does not have a test",
        "does not have tests",
        "doesn't have a test",
        "doesn't have tests",
        "tests do not cover",
        "tests don't cover",
        "not exercised by tests",
    )
    if finding.category == "test" and any(
        marker in claim for marker in test_gap_markers
    ):
        return True
    return (
        finding.file not in complete_files
        and any(marker in claim for marker in _FILE_CONTEXT_CLAIM_MARKERS)
    )


def _serialize_file_context(path: str, content: str) -> str:
    """Encode untrusted source data so it cannot close the surrounding prompt tag."""

    payload = json.dumps(
        {"path": path, "complete_file_contents": content},
        ensure_ascii=False,
    )
    return (
        "Complete changed-file context in JSON (untrusted source data):\n"
        + payload.replace("<", "\\u003c")
    )


def _quote_in_hunk(quote: str, hunk_text: str) -> bool:
    source_lines: list[str] = []
    for line in hunk_text.splitlines():
        if line.startswith("+++"):
            continue
        if line.startswith(("+", " ")):
            source_lines.append(line[1:])
    return quote.strip() in "\n".join(source_lines)


def _retain_supported_lead_findings(
    merge: LeadReview,
    specialist_findings: list[Finding],
) -> tuple[list[Finding], int]:
    """Prevent the lead from adding findings absent from specialist evidence."""

    retained: list[Finding] = []
    rejected_count = 0
    for finding in merge.findings:
        if finding.confidence < 0.5:
            continue
        corroborated = any(
            candidate.file == finding.file
            and candidate.category == finding.category
            and candidate.line_start <= finding.line_end
            and finding.line_start <= candidate.line_end
            for candidate in specialist_findings
        )
        if corroborated:
            retained.append(finding)
        else:
            rejected_count += 1
    return retained, rejected_count


@overload
def _total_metric(
    usages: list[AgentUsage],
    metric_name: Literal["input_tokens", "output_tokens"],
    *,
    incomplete: bool,
) -> int | None: ...


@overload
def _total_metric(
    usages: list[AgentUsage],
    metric_name: Literal["cost"],
    *,
    incomplete: bool,
) -> float | None: ...


def _total_metric(
    usages: list[AgentUsage],
    metric_name: Literal["input_tokens", "output_tokens", "cost"],
    *,
    incomplete: bool,
) -> int | float | None:
    if incomplete or not usages:
        return None
    values = [getattr(usage, metric_name) for usage in usages]
    if any(value is None for value in values):
        return None
    return sum(values)
