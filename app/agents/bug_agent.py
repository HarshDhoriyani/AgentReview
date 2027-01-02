from agno.agent import Agent
from agno.models.groq import Groq

from app.agents.prompts import BUG_SYSTEM_PROMPT
from app.agents.responses import parse_specialist_response
from app.models.schemas import BugFindings, SpecialistReview


def create_bug_agent(model_name: str, api_key: str | None = None) -> Agent:
    """Create the Groq-backed bug review agent."""

    return Agent(
        name="Bug Reviewer",
        model=Groq(id=model_name, api_key=api_key, max_retries=0),
        instructions=[BUG_SYSTEM_PROMPT],
        output_schema=BugFindings,
        parse_response=True,
        telemetry=False,
    )


async def review_bug(
    diff_text: str,
    model_name: str,
    api_key: str | None = None,
    *,
    review_context: str = "",
    agent: Agent | None = None,
) -> SpecialistReview:
    """Review one diff chunk for bug findings."""

    reviewer = agent or create_bug_agent(model_name, api_key)
    response = await reviewer.arun(
        f"<review_context>\n{review_context}\n</review_context>\n"
        f"<diff_data>\n{diff_text}\n</diff_data>",
        output_schema=BugFindings,
    )
    return parse_specialist_response(response, BugFindings)
