import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from app.agents.bug_agent import review_bug
from app.agents.lead_agent import merge_findings
from app.agents.prompts import PROMPT_VERSION
from app.agents.security_agent import review_security
from app.agents.test_agent import review_test
from app.agents.verifier import verify_candidate
from app.config import Settings
from app.ingestion.chunker import ReviewChunk, chunk_diff, is_test_path
from app.ingestion.diff_parser import DiffFile
from app.ingestion.grounding import ground_findings
from app.models.schemas import AgentUsage, Finding, ReviewResult
from app.storage.db import ReviewStorage
from app.utils.retry import retry_async

logger = logging.getLogger(__name__)
_TEST_CONTEXT_CHAR_BUDGET = 4000
MIN_CONFIDENCE = 0.5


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
    """Run specialists per chunk, ground every claim, then let the lead select."""

    def report(stage: str) -> None:
        if progress_callback is not None:
            progress_callback(stage)

    complete = repository_context or {}
    complete_files = set(complete)
    test_context = _build_test_context(chunks)
    semaphore = asyncio.Semaphore(settings.concurrency)
    groq_key = settings.groq_api_key or None

    async def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        async with semaphore:
            return await retry_async(lambda: fn(*args, **kwargs))

    async def review_chunk(chunk: ReviewChunk) -> list[tuple[str, Any]]:
        file_context = (
            _serialize_file_context(chunk.file_path, complete[chunk.file_path])
            if chunk.file_path in complete
            else ""
        )
        chunk_input = (
            f"File path: {chunk.file_path}\n"
            f"Current-file line range: {chunk.line_start}-{chunk.line_end}\n"
            f"{_neutralize(chunk.text)}"
        )
        roles = [
            ("security", review_security, {"review_context": file_context}),
            ("bug", review_bug, {"review_context": file_context}),
            (
                "test",
                review_test,
                {"review_context": test_context, "file_context": file_context},
            ),
        ]
        outcomes = await asyncio.gather(
            *(
                call(fn, chunk_input, settings.specialist_model, groq_key, **kwargs)
                for _, fn, kwargs in roles
            ),
            return_exceptions=True,
        )
        return [(role, outcome) for (role, _, _), outcome in zip(roles, outcomes)]

    report("Running specialist reviewers")
    chunk_outcomes = await asyncio.gather(*(review_chunk(c) for c in chunks))

    report("Grounding findings in the diff")
    failed: set[str] = set()
    usages: list[AgentUsage] = []
    candidates: list[Finding] = []
    raw_count = 0
    rejected_count = 0
    for outcomes in chunk_outcomes:
        for role, outcome in outcomes:
            if isinstance(outcome, BaseException):
                logger.warning("%s reviewer failed: %s", role, outcome)
                failed.add(role)
                continue
            usages.append(outcome.usage)
            raw_count += len(outcome.findings)
            grounded, rejected = ground_findings(
                outcome.findings, chunks, complete_files=complete_files,
            )
            rejected_count += rejected
            candidates.extend(grounded)
    candidates = _dedupe(candidates)

    verifier_rejected = 0
    if settings.verifier_enabled and candidates:
        report("Verifying candidate findings")

        async def check(candidate: Finding) -> bool:
            chunk = _chunk_for(candidate, chunks)
            claim = _neutralize(
                f"Title: {candidate.title}\n"
                f"Explanation: {candidate.explanation}\n"
                f"File: {candidate.file}\n"
                f"Lines: {candidate.line_start}-{candidate.line_end}"
            )
            diff_text = _neutralize(chunk.text) if chunk is not None else ""
            try:
                review = await call(
                    verify_candidate,
                    claim,
                    diff_text,
                    test_context,
                    settings.specialist_model,
                    groq_key,
                )
            except Exception:
                logger.exception("Verifier failed; keeping candidate unverified.")
                failed.add("verifier")
                return True  # fail open, and show the failure in the result
            usages.append(review.usage)
            return review.keep

        decisions = await asyncio.gather(*(check(c) for c in candidates))
        verified = [c for c, keep in zip(candidates, decisions) if keep]
        verifier_rejected = len(candidates) - len(verified)
        candidates = verified

    if candidates:
        report("Merging findings")
        payload = [{"id": i, **c.model_dump()} for i, c in enumerate(candidates)]
        try:
            merge = await call(
                merge_findings,
                payload,
                pr_title,
                [f.path for f in files],
                settings.lead_model,
                settings.google_api_key or None,
            )
            usages.append(merge.usage)
            kept_ids = [i for i in dict.fromkeys(merge.keep_ids)
                        if 0 <= i < len(candidates)]
            selected = [candidates[i] for i in kept_ids]
            summary = merge.summary
        except Exception:
            logger.exception("Lead reviewer failed; listing grounded findings unmerged.")
            failed.add("lead")
            selected = list(candidates)
            summary = "The lead reviewer failed, so grounded findings are listed without merging."
    else:
        selected = []
        summary = "No evidence-backed issues were reported."

    final = [c for c in selected if c.confidence >= MIN_CONFIDENCE]
    filtered = (
        rejected_count
        + verifier_rejected
        + (len(candidates) - len(selected))
        + (len(selected) - len(final))
    )

    _, truncated = chunk_diff(
        files,
        char_budget=settings.chunk_char_budget,
        max_chunks=settings.max_chunks,
    )
    failed_list = sorted(failed)
    incomplete = bool(failed_list)
    result = ReviewResult(
        pr_url=pr_url,
        source_label=source_label,
        findings=final,
        summary=summary,
        specialist_findings_raw_count=raw_count,
        unsupported_findings_filtered=filtered,
        repository_context_files=sorted(complete),
        repository_context_warnings=list(repository_context_warnings),
        models_used={
            "security": settings.specialist_model,
            "bug": settings.specialist_model,
            "test": settings.specialist_model,
            "lead": settings.lead_model,
        },
        prompt_version=PROMPT_VERSION,
        tokens_in=_sum_metric(usages, "input_tokens", incomplete),
        tokens_out=_sum_metric(usages, "output_tokens", incomplete),
        estimated_cost=_sum_metric(usages, "cost", incomplete),
        reviewers_failed=failed_list,
        truncated=truncated,
    )

    owns_storage = storage is None
    review_storage = storage or ReviewStorage(settings.database_url)
    try:
        report("Saving review")
        review_id = review_storage.save_review(result)
    finally:
        if owns_storage:
            review_storage.close()
    report("Review complete")
    return result.model_copy(update={"review_id": review_id})


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """Drop exact repeats (same file, line, category, and title)."""

    seen: set[tuple[str, int, str, str]] = set()
    unique: list[Finding] = []
    for finding in findings:
        key = (finding.file, finding.line_start, finding.category, finding.title.casefold())
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def _build_test_context(chunks: list[ReviewChunk]) -> str:
    """Give test-gap reviewers the changed test hunks, within a budget."""

    test_chunks = [c for c in chunks if is_test_path(c.file_path)]
    if not test_chunks:
        return (
            "This PR changes no test files in the supplied hunks. You cannot see "
            "the full repository, so do not claim tests are absent from it."
        )
    pieces = ["Changed test-file hunks from this PR (untrusted data):"]
    remaining = _TEST_CONTEXT_CHAR_BUDGET
    for chunk in test_chunks:
        block = f"\nFile: {chunk.file_path}\n{_neutralize(chunk.text)}"
        if len(block) > remaining:
            pieces.append("[Test context truncated at character budget.]")
            break
        pieces.append(block)
        remaining -= len(block)
    return "\n".join(pieces)


def _neutralize(text: str) -> str:
    """Stop code from closing the prompt's delimiter tags early."""

    return (
        text.replace("</diff_data>", "[/diff_data]")
        .replace("</review_context>", "[/review_context]")
    )


def _serialize_file_context(path: str, content: str) -> str:
    payload = json.dumps(
        {"path": path, "complete_file_contents": content},
        ensure_ascii=False,
    )
    return (
        "Complete changed-file context in JSON (untrusted source data):\n"
        + payload.replace("<", "\\u003c")
    )


def _sum_metric(usages: list[AgentUsage], name: str, incomplete: bool) -> Any:
    """Total a usage field, or None if any call is incomplete or unreported."""

    if incomplete or not usages:
        return None
    values = [getattr(usage, name) for usage in usages]
    if any(value is None for value in values):
        return None
    return sum(values)

def _chunk_for(finding: Finding, chunks: list[ReviewChunk]) -> ReviewChunk | None:
    """Return the chunk that contains the finding's start line, if any."""

    same_file = [c for c in chunks if c.file_path == finding.file]
    for chunk in same_file:
        if chunk.line_start <= finding.line_start <= chunk.line_end:
            return chunk
    return same_file[0] if same_file else None
