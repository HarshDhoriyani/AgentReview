from agno.agent import Agent
from agno.models.groq import Groq

from app.agents.prompts import TEST_SYSTEM_PROMPT
from app.agents.responses import parse_specialist_response
from app.models.schemas import SpecialistReview, TestFindings as CoverageFindings


def create_test_agent(model_name: str, api_key: str | None = None) -> Agent:
    """Create the Groq-backed test-gap review agent."""

    return Agent(
        name="Test Reviewer",
        model=Groq(id=model_name, api_key=api_key, max_retries=0),
        instructions=[TEST_SYSTEM_PROMPT],
        output_schema=CoverageFindings,
        parse_response=True,
        telemetry=False,
    )


async def review_test(
    diff_text: str,
    model_name: str,
    api_key: str | None = None,
    *,
    review_context: str = "",
    file_context: str = "",
    agent: Agent | None = None,
) -> SpecialistReview:
    """Review one diff chunk with test changes from the full pull request."""

    reviewer = agent or create_test_agent(model_name, api_key)
    prompt = (
        f"<review_context>\n{review_context}\n{file_context}\n</review_context>\n"
        f"<diff_data>\n{diff_text}\n</diff_data>"
    )
    response = await reviewer.arun(
        prompt,
        output_schema=CoverageFindings,
    )
    return parse_specialist_response(response, CoverageFindings)
