from typing import Any

from app.models.schemas import (
    AgentUsage,
    LeadMerge,
    LeadReview,
    SpecialistFindings,
    SpecialistReview,
    VerifierReview,
    VerifierVerdict,
)
from app.utils.retry import classify_error


def _content(response: Any) -> Any:
    """Agno can return an error run instead of raising the provider exception."""
    status = getattr(response, "status", None)
    if str(getattr(status, "value", status)).upper() == "ERROR":
        raise classify_error(RuntimeError(getattr(response, "content", "")))
    return response.content


def parse_specialist_response(
    response: Any, schema: type[SpecialistFindings] = SpecialistFindings,
) -> SpecialistReview:
    """Validate structured specialist findings and extract run metrics."""

    content = _content(response)
    if isinstance(content, schema):
        structured = content
    elif isinstance(content, dict):
        structured = schema.model_validate(content)
    elif isinstance(content, list):
        structured = schema.model_validate({"findings": content})
    else:
        raise ValueError("Specialist returned invalid structured output")
    return SpecialistReview(
        findings=structured.findings,
        usage=usage_from_response(response),
    )


def parse_lead_response(response: Any) -> LeadReview:
    """Validate structured lead output and extract run metrics."""

    content = _content(response)
    if isinstance(content, LeadMerge):
        structured = content
    elif isinstance(content, dict):
        structured = LeadMerge.model_validate(content)
    else:
        raise ValueError("Lead agent returned invalid structured output")
    return LeadReview(
        keep_ids=structured.keep_ids,
        summary=structured.summary,
        usage=usage_from_response(response),
    )


def parse_verifier_response(response: Any) -> VerifierReview:
    """Validate the verifier's yes/no verdict and extract run metrics."""

    content = _content(response)
    if isinstance(content, VerifierVerdict):
        structured = content
    elif isinstance(content, dict):
        structured = VerifierVerdict.model_validate(content)
    else:
        raise ValueError("Verifier returned invalid structured output")
    return VerifierReview(
        keep=structured.verdict == "yes",
        reason=structured.reason,
        usage=usage_from_response(response),
    )


def usage_from_response(response: Any) -> AgentUsage:
    """Return token and cost metrics from an Agno run response, if present."""

    metrics = getattr(response, "metrics", None)
    if metrics is None:
        return AgentUsage()
    return AgentUsage(
        input_tokens=getattr(metrics, "input_tokens", None),
        output_tokens=getattr(metrics, "output_tokens", None),
        cost=getattr(metrics, "cost", None),
    )
