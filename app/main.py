import asyncio
import logging
from collections.abc import Callable

import streamlit as st

from app.agents.pipeline import run_review
from app.config import get_settings
from app.ingestion.chunker import chunk_diff
from app.ingestion.diff_parser import parse_unified_diff
from app.ingestion.github_client import GitHubClientError, fetch_pull_request
from app.models.schemas import Finding, ReviewResult, StoredReview
from app.storage.db import ReviewStorage


logger = logging.getLogger(__name__)
SEVERITY_ORDER = ("critical", "high", "medium", "low")


@st.cache_resource
def get_storage(database_url: str) -> ReviewStorage:
    """Create one reusable database connection pool for the Streamlit app."""

    return ReviewStorage(database_url)


def group_findings_by_severity(
    findings: list[Finding],
) -> dict[str, list[tuple[int, Finding]]]:
    """Group findings in severity order while retaining their stable indexes."""

    groups: dict[str, list[tuple[int, Finding]]] = {
        severity: [] for severity in SEVERITY_ORDER
    }
    for index, finding in enumerate(findings):
        groups[finding.severity].append((index, finding))
    return {severity: items for severity, items in groups.items() if items}


def _render_sidebar(storage: ReviewStorage) -> None:
    st.sidebar.header("Review history")
    history = storage.list_reviews(limit=30)
    if not history:
        st.sidebar.caption("Completed reviews will appear here.")
        return

    for item in history:
        title = item.pr_url or item.source_label
        label = f"{title} · {item.created_at.strftime('%Y-%m-%d %H:%M')}"
        if st.sidebar.button(label, key=f"history_{item.review_id}"):
            st.session_state["current_review_id"] = item.review_id


def _render_review(
    stored: StoredReview,
    storage: ReviewStorage,
) -> None:
    result = stored.result
    st.subheader("Review summary")
    st.write(result.summary)

    if result.truncated:
        st.warning("The review was truncated because the chunk limit was reached.")
    if result.reviewers_failed:
        st.warning("Review incomplete. Failed reviewers: " + ", ".join(result.reviewers_failed))
        for role, failure in result.reviewer_failures.items():
            st.caption(f"{role.capitalize()} · {failure.describe()}")
        if "verifier" in result.reviewers_failed:
            st.warning("Some findings could not be verified and were retained for manual review.")
    if result.repository_context_files:
        st.caption(
            "Complete changed-file context included: "
            + ", ".join(result.repository_context_files)
        )
    for warning in result.repository_context_warnings:
        st.warning(warning)

    metric_columns = st.columns(3)
    metric_columns[0].metric(
        "Input tokens",
        _format_count(result.tokens_in),
    )
    metric_columns[1].metric(
        "Output tokens",
        _format_count(result.tokens_out),
    )
    metric_columns[2].metric(
        "Estimated cost",
        _format_cost(result.estimated_cost),
    )
    st.caption(
        f"Raw specialist findings: {result.specialist_findings_raw_count} · "
        f"Models: {', '.join(sorted(set(result.models_used.values())))}"
    )
    if result.unsupported_findings_filtered:
        st.caption(
            f"Candidate findings filtered or merged: "
            f"{result.unsupported_findings_filtered}"
        )

    st.subheader(f"Findings ({len(result.findings)})")
    groups = group_findings_by_severity(result.findings)
    if not groups:
        if not result.reviewers_failed and not result.truncated:
            st.success("No findings were reported.")
        return

    labels = ("Undecided", "Accept", "Dismiss")
    decision_values = {
        "Undecided": None,
        "Accept": "accepted",
        "Dismiss": "dismissed",
    }
    for severity in SEVERITY_ORDER:
        items = groups.get(severity)
        if not items:
            continue
        st.markdown(f"### {severity.title()} ({len(items)})")
        for index, finding in items:
            with st.container(border=True):
                st.markdown(f"**{finding.title}**")
                st.caption(
                    f"{finding.file}:{finding.line_start}-{finding.line_end} · "
                    f"{finding.category} · confidence {finding.confidence:.0%}"
                )
                st.write(finding.explanation)
                if finding.suggested_fix:
                    st.markdown("Suggested fix")
                    st.code(finding.suggested_fix)

                current = stored.decisions.get(index)
                selected_index = {
                    None: 0,
                    "accepted": 1,
                    "dismissed": 2,
                }[current]
                selection = st.selectbox(
                    "Decision",
                    labels,
                    index=selected_index,
                    key=f"decision_{stored.review_id}_{index}",
                )
                updated = decision_values[selection]
                if updated != current:
                    storage.set_finding_decision(
                        stored.review_id,
                        index,
                        updated,
                    )


def _format_count(value: int | None) -> str:
    return f"{value:,}" if value is not None else "Unavailable"


def _format_cost(value: float | None) -> str:
    return f"${value:.6f}" if value is not None else "Unavailable"


def _start_review(
    *,
    source_label: str,
    diff_text: str | None = None,
    pr_url: str | None = None,
    include_file_context: bool = False,
    progress: Callable[[str], None],
) -> bool:
    settings = get_settings()
    storage = get_storage(settings.database_url)

    try:
        pr_title = source_label
        repository_context: dict[str, str] = {}
        repository_context_warnings: tuple[str, ...] = ()
        if pr_url:
            progress("Fetching pull request metadata and diff")
            pull_request = asyncio.run(
                fetch_pull_request(
                    pr_url,
                    token=settings.github_token,
                    max_diff_bytes=settings.max_diff_bytes,
                    include_file_context=include_file_context,
                )
            )
            diff_text = pull_request.diff
            pr_title = pull_request.title
            repository_context = pull_request.file_contexts
            repository_context_warnings = pull_request.context_warnings

        if not diff_text or not diff_text.strip():
            raise ValueError("The diff is empty.")

        progress("Parsing diff and building review chunks")
        files = parse_unified_diff(diff_text)
        chunks, _ = chunk_diff(
            files,
            char_budget=settings.chunk_char_budget,
            max_chunks=settings.max_chunks,
        )
        if not files or not chunks:
            raise ValueError(
                "No reviewable code changes were found. "
                "The diff may contain only skipped or unsupported files."
            )

        result: ReviewResult = asyncio.run(
            run_review(
                diff_text,
                files,
                chunks,
                settings=settings,
                pr_url=pr_url,
                pr_title=pr_title,
                source_label=source_label,
                repository_context=repository_context,
                repository_context_warnings=repository_context_warnings,
                storage=storage,
                progress_callback=progress,
            )
        )
        st.session_state["current_review_id"] = result.review_id
        return not (result.reviewers_failed or result.truncated)
    except (GitHubClientError, ValueError) as error:
        logger.warning("Could not complete the code review: %s", error)
        st.error(str(error))
        return False
    except Exception:
        logger.exception("Unexpected error while reviewing code")
        st.error("The review failed. Check the application logs for details.")
        return False


def main() -> None:
    """Render the Streamlit code-review interface."""

    st.set_page_config(page_title="Code Review Assistant", layout="wide")
    st.title("Multi-agent Code Review")
    settings = get_settings()
    storage = get_storage(settings.database_url)
    _render_sidebar(storage)

    pull_request_tab, diff_tab = st.tabs(["GitHub pull request", "Paste a diff"])
    with pull_request_tab:
        with st.form("pull_request_form"):
            pr_url = st.text_input(
                "GitHub pull request URL",
                placeholder="https://github.com/owner/repository/pull/123",
            )
            include_file_context = st.checkbox(
                "Fetch full contents of changed text files",
                value=False,
                help=(
                    "Optional. Fetches up to 8 changed files (16 KB each, "
                    "64 KB total) from the PR head to verify context-dependent "
                    "claims. This sends more code to the configured AI providers "
                    "and may use more tokens."
                ),
            )
            submit_pr = st.form_submit_button("Run review")
        if submit_pr:
            with st.status("Preparing pull request review...", expanded=True) as status:
                success = _start_review(
                    source_label="GitHub pull request",
                    pr_url=pr_url,
                    include_file_context=include_file_context,
                    progress=lambda stage: status.update(label=stage),
                )
                status.update(
                    label="Review finished" if success else "Review incomplete or failed",
                    state="complete" if success else "error",
                )

    with diff_tab:
        with st.form("raw_diff_form"):
            diff_text = st.text_area(
                "Unified diff",
                height=300,
                placeholder="Paste a unified diff here...",
            )
            submit_diff = st.form_submit_button("Run review")
        if submit_diff:
            with st.status("Preparing diff review...", expanded=True) as status:
                success = _start_review(
                    source_label="Pasted diff",
                    diff_text=diff_text,
                    progress=lambda stage: status.update(label=stage),
                )
                status.update(
                    label="Review finished" if success else "Review incomplete or failed",
                    state="complete" if success else "error",
                )

    review_id = st.session_state.get("current_review_id")
    if review_id is not None:
        stored = storage.get_review(review_id)
        if stored is not None:
            _render_review(stored, storage)


if __name__ == "__main__":
    main()
