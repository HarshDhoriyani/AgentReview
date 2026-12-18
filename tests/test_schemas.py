import pytest
from pydantic import ValidationError

from app.models.schemas import Finding


def test_valid_finding() -> None:
    finding = Finding(
        file="app.py",
        line_start=10,
        line_end=12,
        category="bug",
        severity="high",
        confidence=0.9,
        title="Index can be out of range",
        explanation="The loop does not guard an empty list.",
    )
    assert finding.line_end == 12


@pytest.mark.parametrize(
    "field,value",
    [
        ("severity", "urgent"),
        ("confidence", 1.1),
        ("confidence", -0.1),
        ("title", "x" * 121),
    ],
)
def test_invalid_finding_fields(field: str, value: object) -> None:
    data = {
        "file": "app.py",
        "line_start": 1,
        "line_end": 1,
        "category": "bug",
        "severity": "low",
        "confidence": 0.5,
        "title": "Valid title",
        "explanation": "Valid explanation",
    }
    data[field] = value
    with pytest.raises(ValidationError):
        Finding(**data)


def test_line_end_cannot_precede_line_start() -> None:
    with pytest.raises(ValidationError):
        Finding(
            file="app.py",
            line_start=5,
            line_end=4,
            category="bug",
            severity="low",
            confidence=0.5,
            title="Invalid range",
            explanation="Line range is reversed.",
        )
