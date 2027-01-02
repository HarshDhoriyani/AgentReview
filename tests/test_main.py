from app.main import group_findings_by_severity
from app.models.schemas import Finding


def make_finding(severity: str, title: str) -> Finding:
    return Finding(
        file="app.py",
        line_start=1,
        line_end=1,
        category="bug",
        severity=severity,  # type: ignore[arg-type]
        confidence=0.8,
        title=title,
        explanation="Concrete issue.",
    )


def test_findings_are_grouped_in_severity_order_and_keep_indexes() -> None:
    grouped = group_findings_by_severity([
        make_finding("low", "Minor"),
        make_finding("critical", "Critical"),
        make_finding("high", "High"),
        make_finding("critical", "Critical 2"),
    ])

    assert list(grouped) == ["critical", "high", "low"]
    assert [index for index, _ in grouped["critical"]] == [1, 3]


def test_incomplete_review_never_displays_clean_success(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from app import main
    from app.models.schemas import ReviewerFailure, ReviewResult

    ui = MagicMock()
    monkeypatch.setattr(main, "st", ui)
    result = ReviewResult(
        source_label="test", prompt_version="v1.9", summary="Incomplete",
        reviewers_failed=["verifier"],
        reviewer_failures={"verifier": ReviewerFailure(
            provider="Groq", reason="daily_quota", retry_after_seconds=864,
        )},
    )
    main._render_review(SimpleNamespace(result=result), MagicMock())
    ui.success.assert_not_called()
    assert "could not be verified" in str(ui.warning.call_args_list)
    assert "Groq" in str(ui.caption.call_args_list)
    assert "864 seconds" in str(ui.caption.call_args_list)
