from datetime import datetime

import pytest

from app.models.schemas import Finding, ReviewResult
from app.storage.db import ReviewStorage


def create_review(label: str) -> ReviewResult:
    return ReviewResult(
        source_label=label,
        summary=f"Review summary for {label}",
        prompt_version="v1.0",
        findings=[
            Finding(
                file="app.py",
                line_start=2,
                line_end=2,
                category="bug",
                severity="medium",
                confidence=0.8,
                title="Incorrect condition",
                explanation="The condition excludes a valid boundary.",
            )
        ],
    )


def test_review_round_trip_and_decision_persistence() -> None:
    storage = ReviewStorage("sqlite:///:memory:")
    review_id = storage.save_review(create_review("sample"))

    details = storage.get_review(review_id)

    assert details is not None
    assert details.review_id == review_id
    assert details.result.review_id == review_id
    assert details.result.source_label == "sample"
    assert details.result.findings[0].title == "Incorrect condition"
    assert details.decisions == {}

    storage.set_finding_decision(review_id, 0, "accepted")
    assert storage.get_review(review_id).decisions == {0: "accepted"}

    storage.set_finding_decision(review_id, 0, "dismissed")
    assert storage.get_review(review_id).decisions == {0: "dismissed"}

    storage.set_finding_decision(review_id, 0, None)
    assert storage.get_review(review_id).decisions == {}
    storage.close()


def test_review_history_is_newest_first_and_limited() -> None:
    storage = ReviewStorage("sqlite:///:memory:")
    storage.save_review(create_review("first"))
    storage.save_review(create_review("second"))

    history = storage.list_reviews(limit=1)

    assert len(history) == 1
    assert history[0].source_label == "second"
    assert isinstance(history[0].created_at, datetime)
    storage.close()


def test_reviews_survive_storage_reopen(tmp_path) -> None:
    database_path = tmp_path / "reviews.db"
    database_url = f"sqlite:///{database_path.as_posix()}"
    first_storage = ReviewStorage(database_url)
    review_id = first_storage.save_review(create_review("persistent"))
    first_storage.close()

    reopened_storage = ReviewStorage(database_url)
    details = reopened_storage.get_review(review_id)

    assert details is not None
    assert details.result.source_label == "persistent"
    reopened_storage.close()


def test_decision_rejects_missing_review_and_invalid_finding_index() -> None:
    storage = ReviewStorage("sqlite:///:memory:")
    review_id = storage.save_review(create_review("one finding"))

    with pytest.raises(ValueError, match="Review not found"):
        storage.set_finding_decision(review_id + 100, 0, "accepted")
    with pytest.raises(ValueError, match="finding index"):
        storage.set_finding_decision(review_id, 1, "accepted")
    storage.close()


def test_storage_requires_sqlite_url() -> None:
    with pytest.raises(ValueError, match="SQLite"):
        ReviewStorage("postgresql://localhost/reviews")
