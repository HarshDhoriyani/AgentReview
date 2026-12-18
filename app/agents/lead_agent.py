from agno.agent import Agent
from agno.models.google import Gemini

from app.agents.prompts import LEAD_SYSTEM_PROMPT
from app.agents.responses import parse_lead_response
from app.models.schemas import LeadMerge, LeadReview


def create_lead_agent(model_name: str, api_key: str | None = None) -> Agent:
    """Create the Gemini lead merge agent."""

    return Agent(
        name="Lead Reviewer",
        model=Gemini(id=model_name, api_key=api_key),
        instructions=[LEAD_SYSTEM_PROMPT],
        output_schema=LeadMerge,
        parse_response=True,
        telemetry=False,
    )


async def merge_findings(
    findings: list[dict],
    pr_title: str,
    file_list: list[str],
    model_name: str,
    api_key: str | None = None,
    *,
    agent: Agent | None = None,
) -> LeadReview:
    """Deduplicate and summarize specialist findings without reviewing code."""

    reviewer = agent or create_lead_agent(model_name, api_key)
    payload = {
        "pr_title": pr_title,
        "file_list": file_list,
        "specialist_findings": findings,
    }
    response = await reviewer.arun(
        str(payload),
        output_schema=LeadMerge,
    )
    return parse_lead_response(response)
