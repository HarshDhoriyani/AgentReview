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
