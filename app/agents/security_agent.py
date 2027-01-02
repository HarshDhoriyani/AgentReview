from agno.agent import Agent
from agno.models.groq import Groq

from app.agents.prompts import SECURITY_SYSTEM_PROMPT
from app.agents.responses import parse_specialist_response
from app.models.schemas import SpecialistFindings, SpecialistReview


def create_security_agent(model_name: str, api_key: str | None = None) -> Agent:
    """Create the Groq-backed security review agent."""

    model = Groq(id=model_name, api_key=api_key, max_retries=0)
    return Agent(
        name="Security Reviewer",
        model=model,
        instructions=[SECURITY_SYSTEM_PROMPT],
        output_schema=SpecialistFindings,
        parse_response=True,
        telemetry=False,
    )


async def review_security(
    diff_text: str,
    model_name: str,
    api_key: str | None = None,
    *,
    review_context: str = "",
    agent: Agent | None = None,
) -> SpecialistReview:
    """Review one diff chunk and validate the returned structured findings."""

    reviewer = agent or create_security_agent(model_name, api_key)
    response = await reviewer.arun(
        f"<review_context>\n{review_context}\n</review_context>\n"
        f"<diff_data>\n{diff_text}\n</diff_data>",
        output_schema=SpecialistFindings,
    )
    return parse_specialist_response(response)
