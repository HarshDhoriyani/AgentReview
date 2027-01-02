import asyncio
import json
import logging
import math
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
from app.models.schemas import AgentUsage, BugFinding, Finding, ReviewerFailure, ReviewResult
from app.storage.db import ReviewStorage
from app.utils.retry import ProviderBlocked, ProviderError, classify_error, retry_async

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
    groq_interval_seconds: float = 0,
) -> ReviewResult:
    """Run specialists per chunk, ground every claim, then let the lead select."""

    def report(stage: str) -> None:
        if progress_callback is not None:
            progress_callback(stage)

    complete = repository_context or {}
    _, truncated = chunk_diff(
        files,
        char_budget=settings.chunk_char_budget,
        max_chunks=settings.max_chunks,
    )
    added_files = {f.path for f in files if f.status == "added"}
    test_context, visible_tests, tests_incomplete = _build_test_context(chunks, truncated)
    semaphore = asyncio.Semaphore(settings.concurrency)
    groq_key = settings.groq_api_key or None

    failures: dict[str, ReviewerFailure] = {}
    blocked: dict[str, ProviderError] = {}
    cooldown: dict[str, float] = {}
    loop = asyncio.get_running_loop()

    async def call(role: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        provider = "Google" if role == "lead" else "Groq"

        async def attempt() -> Any:
            while provider not in blocked:
                remaining = cooldown.get(provider, 0) - loop.time()
                if remaining <= 0:
                    break
                await asyncio.sleep(remaining)
            if provider in blocked:
                raise ProviderBlocked(blocked[provider])
            if provider == "Groq" and groq_interval_seconds > 0:
                cooldown[provider] = loop.time() + groq_interval_seconds
            return await fn(*args, **kwargs)

        def backoff(wait: float) -> None:
            cooldown[provider] = max(cooldown.get(provider, 0), loop.time() + wait)
            report(f"{provider} retry in {math.ceil(wait)}s ({role})")

        async with semaphore:
            try:
                return await retry_async(attempt, on_retry=backoff)
            except Exception as error:
                failure = classify_error(error)
                if failure.reason in {"authentication", "daily_quota", "rate_limit"}:
                    blocked[provider] = failure
                detail = ReviewerFailure(
                    provider=provider, reason=failure.reason,
                    retry_after_seconds=(
                        math.ceil(failure.retry_after) if failure.retry_after is not None else None
                    ),
                )
                if failures.get(role) != detail:
                    failures[role] = detail
                    logger.warning("%s reviewer: %s", role, detail.describe())
                raise

    async def review_chunk(chunk: ReviewChunk) -> list[tuple[str, Any]]:
        file_context = (
            _serialize_file_context(chunk.file_path, complete[chunk.file_path])
            if chunk.file_path in complete
            else ""
        )
        chunk_input = (
            f"File path: {_neutralize(chunk.file_path)}\n"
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
                call(role, fn, chunk_input, settings.specialist_model, groq_key, **kwargs)
                for role, fn, kwargs in roles
            ),
            return_exceptions=True,
        )
        return [(role, outcome) for (role, _, _), outcome in zip(roles, outcomes)]

    report("Running specialist reviewers")
    chunk_outcomes = await asyncio.gather(*(review_chunk(c) for c in chunks))

    report("Grounding findings in the diff")
    usages: list[AgentUsage] = []
    # Preserve the originating hunk for cross-file verification.
    unique: dict[tuple[str, int, str, str], tuple[Finding, ReviewChunk]] = {}
    raw_count = 0
    for chunk, outcomes in zip(chunks, chunk_outcomes):
        for role, outcome in outcomes:
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError):
                    raise outcome
                continue
            usages.append(outcome.usage)
            raw_count += len(outcome.findings)
            # Only the test specialist sees other files, and only the hunks
            # that fit in its context. Full-file context is local to this call.
            visible = [chunk]
            if role == "test":
                visible.extend(c for c in visible_tests if c is not chunk)
            # A changed result alone cannot establish a defect. Only the test
            # specialist has the coverage context to independently report a gap.
            eligible = [
                claim for claim in outcome.findings
                if not (isinstance(claim, BugFinding) and claim.basis == "behavior_change_only")
            ]
            grounded, _ = ground_findings(
                eligible, visible, complete_files={chunk.file_path} & complete.keys(),
            )
            for finding in grounded:
                if finding.confidence < MIN_CONFIDENCE:
                    continue
                # Source citations from the test specialist are coverage claims.
                # Problems in a changed test itself can still be demonstrated.
                if (
                    finding.category == "test"
                    and not is_test_path(finding.file)
                    and (tests_incomplete or finding.file in added_files)
                ):
                    continue
                key = (finding.file, finding.line_start, finding.category, finding.title.casefold())
                if key not in unique or finding.confidence > unique[key][0].confidence:
                    unique[key] = finding, chunk
    candidates = [finding for finding, _ in unique.values()]

    if settings.verifier_enabled and candidates:
        report("Verifying candidate findings")

        async def check(candidate: Finding, origin: ReviewChunk) -> bool:
            chunk = _chunk_for(candidate, chunks)
            claim = _neutralize(
                f"Category: {candidate.category}\n"
                f"Title: {candidate.title}\n"
                f"Explanation: {candidate.explanation}\n"
                f"File: {candidate.file}\n"
                f"Lines: {candidate.line_start}-{candidate.line_end}"
            )
            diff_text = _neutralize(chunk.text)
            context = test_context
            if origin is not chunk:
                context += _neutralize(f"\nRelated diff for {origin.file_path}:\n{origin.text}")
            if candidate.file in complete:
                context += "\n" + _serialize_file_context(candidate.file, complete[candidate.file])
            try:
                review = await call(
                    "verifier",
                    verify_candidate,
                    claim,
                    diff_text,
                    context,
                    settings.specialist_model,
                    groq_key,
                )
            except Exception:
                return True  # fail open, and show the failure in the result
            usages.append(review.usage)
            return review.keep

        decisions = await asyncio.gather(*(check(c, origin) for c, origin in unique.values()))
        candidates = [c for c, keep in zip(candidates, decisions) if keep]

    if candidates:
        report("Merging findings")
        payload = [{"id": i, **c.model_dump()} for i, c in enumerate(candidates)]
        try:
            merge = await call(
                "lead",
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
            summary = merge.summary if selected else "No evidence-backed issues were reported."
        except Exception:
            selected = list(candidates)
            summary = "The lead reviewer failed, so grounded findings are listed without merging."
    else:
        selected = []
        summary = "No evidence-backed issues were reported."

    failed_list = sorted(failures)
    incomplete = bool(failed_list)
    if incomplete and not selected:
        summary = "Review incomplete. No findings were confirmed in the completed checks."
    result = ReviewResult(
        pr_url=pr_url,
        source_label=source_label,
        findings=selected,
        summary=summary,
        specialist_findings_raw_count=raw_count,
        unsupported_findings_filtered=raw_count - len(selected),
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
        reviewer_failures=failures,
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
    report("Review incomplete" if incomplete or truncated else "Review complete")
    return result.model_copy(update={"review_id": review_id})


def _build_test_context(
    chunks: list[ReviewChunk], truncated: bool,
) -> tuple[str, list[ReviewChunk], bool]:
    """Give test-gap reviewers the changed test hunks, within a budget."""

    test_chunks = [c for c in chunks if is_test_path(c.file_path)]
    if not test_chunks and not truncated:
        return (
            "This PR changes no test files in the supplied hunks. You cannot see "
            "the full repository, so do not claim tests are absent from it.",
            [], False,
        )
    pieces = ["Changed test-file hunks from this PR (untrusted data):"]
    remaining = _TEST_CONTEXT_CHAR_BUDGET
    visible = []
    for chunk in test_chunks:
        block = f"\nFile: {_neutralize(chunk.file_path)}\n{_neutralize(chunk.text)}"
        if len(block) > remaining:
            truncated = True
            break
        pieces.append(block)
        visible.append(chunk)
        remaining -= len(block)
    if truncated:
        pieces.append("[Incomplete diff or test context. Do not report test gaps.]")
    return "\n".join(pieces), visible, truncated


def _neutralize(text: str) -> str:
    """Stop code from closing the prompt's delimiter tags early."""

    return (
        text.replace("</diff_data>", "[/diff_data]")
        .replace("</claim>", "[/claim]")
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


def _chunk_for(finding: Finding, chunks: list[ReviewChunk]) -> ReviewChunk:
    """Locate the grounded addition, skipping deletion-only chunks at the same line."""

    return next(
        chunk for chunk in chunks
        if chunk.file_path == finding.file
        and any(line.sign == "+" and line.number == finding.line_start for line in chunk.lines)
    )
