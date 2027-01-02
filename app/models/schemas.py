from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


FindingCategory = Literal["security", "bug", "test"]
FindingSeverity = Literal["critical", "high", "medium", "low"]
ReviewDecision = Literal["accepted", "dismissed"]


class Finding(BaseModel):
    """A concrete code-review finding tied to a current-file line range."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    category: FindingCategory
    severity: FindingSeverity
    confidence: float = Field(ge=0.0, le=1.0)
    title: str = Field(min_length=1, max_length=120)
    explanation: str = Field(min_length=1)
    suggested_fix: str | None = None

    def model_post_init(self, __context: object) -> None:
        if self.line_end < self.line_start:
            raise ValueError("line_end must be greater than or equal to line_start")


class SpecialistFinding(Finding):
    """A specialist claim. evidence must be a substring of one changed line."""

    evidence: str = Field(min_length=1, max_length=500)
    # True when the claim depends on code outside the shown lines
    # (declarations, scope, duplicates, undefined names).
    needs_full_file: bool = False


class SpecialistFindings(BaseModel):
    """Typed wrapper for a specialist's structured Finding list."""

    model_config = ConfigDict(extra="forbid")

    findings: list[SpecialistFinding] = Field(default_factory=list)


class BugFinding(SpecialistFinding):
    category: Literal["bug"]
    basis: Literal["observable_failure", "contract_violation", "behavior_change_only"]


class BugFindings(SpecialistFindings):
    findings: list[BugFinding] = Field(default_factory=list)


class TestFinding(SpecialistFinding):
    category: Literal["test"]


class TestFindings(SpecialistFindings):
    findings: list[TestFinding] = Field(default_factory=list)


class LeadMerge(BaseModel):
    """Lead output: ids of candidate findings to keep, plus a summary."""

    model_config = ConfigDict(extra="forbid")

    keep_ids: list[int] = Field(default_factory=list)
    summary: str = Field(max_length=2500)


class AgentUsage(BaseModel):
    """Usage telemetry returned by one provider run when available."""

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0.0)


class SpecialistReview(BaseModel):
    """Validated specialist findings and provider usage."""

    findings: list[SpecialistFinding] = Field(default_factory=list)
    usage: AgentUsage = Field(default_factory=AgentUsage)


class LeadReview(BaseModel):
    """Validated lead-agent merge and provider usage."""

    keep_ids: list[int] = Field(default_factory=list)
    summary: str = Field(max_length=2500)
    usage: AgentUsage = Field(default_factory=AgentUsage)


class ReviewerFailure(BaseModel):
    provider: Literal["Groq", "Google"]
    reason: str
    retry_after_seconds: int | None = Field(default=None, ge=0)

    def describe(self) -> str:
        message = {
            "daily_quota": "Daily quota exhausted.",
            "rate_limit": "Rate limit reached.",
            "authentication": "Check the API key and model permissions.",
            "unavailable": "Service unavailable or request timed out.",
            "invalid_response": "The model returned an invalid response.",
        }.get(self.reason, "The provider request failed.")
        if self.retry_after_seconds is not None:
            message += f" Suggested wait at failure time was {self.retry_after_seconds} seconds."
        return f"{self.provider} — {message}"


class ReviewResult(BaseModel):
    """The final result of reviewing one pull request or raw diff."""

    model_config = ConfigDict(extra="forbid")

    review_id: int | None = None
    pr_url: str | None = None
    source_label: str
    findings: list[Finding] = Field(default_factory=list)
    summary: str
    specialist_findings_raw_count: int = Field(default=0, ge=0)
    unsupported_findings_filtered: int = Field(default=0, ge=0)
    repository_context_files: list[str] = Field(default_factory=list)
    repository_context_warnings: list[str] = Field(default_factory=list)
    models_used: dict[str, str] = Field(default_factory=dict)
    prompt_version: str
    tokens_in: int | None = Field(default=None, ge=0)
    tokens_out: int | None = Field(default=None, ge=0)
    estimated_cost: float | None = Field(default=None, ge=0.0)
    reviewers_failed: list[str] = Field(default_factory=list)
    reviewer_failures: dict[str, ReviewerFailure] = Field(default_factory=dict)
    truncated: bool = False


class ReviewHistory(BaseModel):
    """Summary information for one saved review."""

    review_id: int
    created_at: datetime
    source_label: str
    pr_url: str | None = None
    summary: str
    finding_count: int = Field(ge=0)


class StoredReview(BaseModel):
    """A saved review and its user decisions."""

    review_id: int
    created_at: datetime
    result: ReviewResult
    decisions: dict[int, ReviewDecision] = Field(default_factory=dict)


class VerifierVerdict(BaseModel):
    """Structured yes/no answer from the verifier for one candidate finding."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["yes", "no"]
    reason: str = Field(min_length=1, max_length=300)


class VerifierReview(BaseModel):
    """Verifier decision for one candidate, with provider usage."""

    keep: bool
    reason: str = ""
    usage: AgentUsage = Field(default_factory=AgentUsage)
