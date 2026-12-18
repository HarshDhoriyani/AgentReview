import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    desc,
    event,
    select,
)
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.schemas import ReviewDecision, ReviewHistory, ReviewResult, StoredReview


DecisionInput = ReviewDecision | None


class Base(DeclarativeBase):
    """Base class for SQLite storage tables."""


class ReviewRow(Base):
    """Serialized review result and its history metadata."""

    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    result_json: Mapped[str] = mapped_column(Text, nullable=False)


class FindingDecisionRow(Base):
    """Accept/dismiss decision for one finding in a saved review."""

    __tablename__ = "finding_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('accepted', 'dismissed')",
            name="ck_finding_decisions_value",
        ),
    )

    review_id: Mapped[int] = mapped_column(
        ForeignKey("reviews.id", ondelete="CASCADE"),
        primary_key=True,
    )
    finding_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)


class ReviewStorage:
    """Persist review history and finding decisions in a SQLite database."""

    def __init__(self, database_url: str) -> None:
        """Create storage and initialize its tables."""

        url = make_url(database_url)
        if url.get_backend_name() != "sqlite":
            raise ValueError("ReviewStorage requires a SQLite database URL")

        database = url.database
        if database and database != ":memory:" and not database.startswith("file:"):
            Path(database).expanduser().resolve().parent.mkdir(
                parents=True,
                exist_ok=True,
            )

        engine_options: dict[str, object] = {
            "connect_args": {"check_same_thread": False},
        }
        if database in (None, "", ":memory:"):
            engine_options["poolclass"] = StaticPool

        self._engine = create_engine(database_url, **engine_options)
        if url.get_backend_name() == "sqlite":
            event.listen(self._engine, "connect", self._enable_foreign_keys)
        self._session_factory = sessionmaker(self._engine, expire_on_commit=False)
        Base.metadata.create_all(self._engine)

    @staticmethod
    def _enable_foreign_keys(
        connection: sqlite3.Connection,
        record: object,
    ) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    def save_review(self, result: ReviewResult) -> int:
        """Save a review and return its generated database identifier."""

        with self._session_factory.begin() as session:
            row = ReviewRow(
                created_at=datetime.now(timezone.utc),
                result_json="{}",
            )
            session.add(row)
            session.flush()
            stored_result = result.model_copy(update={"review_id": row.id})
            row.result_json = stored_result.model_dump_json()
            return row.id

    def list_reviews(self, *, limit: int = 20) -> list[ReviewHistory]:
        """List recent reviews, newest first."""

        if limit < 1:
            raise ValueError("limit must be at least 1")
        with self._session_factory() as session:
            rows = session.scalars(
                select(ReviewRow)
                .order_by(desc(ReviewRow.created_at), desc(ReviewRow.id))
                .limit(limit)
            ).all()
            return [
                ReviewHistory(
                    review_id=row.id,
                    created_at=row.created_at,
                    source_label=(result := ReviewResult.model_validate_json(
                        row.result_json
                    )).source_label,
                    pr_url=result.pr_url,
                    summary=result.summary,
                    finding_count=len(result.findings),
                )
                for row in rows
            ]

    def get_review(self, review_id: int) -> StoredReview | None:
        """Load a saved review and all finding decisions."""

        with self._session_factory() as session:
            row = session.get(ReviewRow, review_id)
            if row is None:
                return None

            decisions = session.scalars(
                select(FindingDecisionRow).where(
                    FindingDecisionRow.review_id == review_id
                )
            ).all()
            result = ReviewResult.model_validate_json(row.result_json)
            return StoredReview(
                review_id=row.id,
                created_at=row.created_at,
                result=result,
                decisions={
                    decision.finding_index: decision.decision
                    for decision in decisions
                },
            )

    def set_finding_decision(
        self,
        review_id: int,
        finding_index: int,
        decision: DecisionInput,
    ) -> None:
        """Save or clear a finding's accepted/dismissed decision."""

        if finding_index < 0:
            raise ValueError("finding index must be non-negative")
        if decision not in (None, "accepted", "dismissed"):
            raise ValueError("decision must be 'accepted', 'dismissed', or None")

        with self._session_factory.begin() as session:
            review = session.get(ReviewRow, review_id)
            if review is None:
                raise ValueError(f"Review not found: {review_id}")
            result = ReviewResult.model_validate_json(review.result_json)
            if finding_index >= len(result.findings):
                raise ValueError(f"Invalid finding index: {finding_index}")

            key = (review_id, finding_index)
            current = session.get(FindingDecisionRow, key)
            if decision is None:
                if current is not None:
                    session.delete(current)
            elif current is None:
                session.add(
                    FindingDecisionRow(
                        review_id=review_id,
                        finding_index=finding_index,
                        decision=decision,
                    )
                )
            else:
                current.decision = decision

    def close(self) -> None:
        """Dispose the database connection pool."""

        self._engine.dispose()
