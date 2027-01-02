from agno.agent import Agent
from agno.models.groq import Groq

from app.agents.prompts import VERIFIER_SYSTEM_PROMPT
from app.agents.responses import parse_verifier_response
from app.models.schemas import VerifierReview, VerifierVerdict


def create_verifier_agent(model_name: str, api_key: str | None = None) -> Agent:
    """Create the Groq-backed verifier agent that checks one candidate claim."""

    return Agent(
        name="Verifier",
        model=Groq(id=model_name, api_key=api_key, max_retries=0),
        instructions=[VERIFIER_SYSTEM_PROMPT],
        output_schema=VerifierVerdict,
        parse_response=True,
        telemetry=False,
    )


async def verify_candidate(
    claim: str,
    diff_text: str,
    test_context: str,
    model_name: str,
    api_key: str | None = None,
    *,
    agent: Agent | None = None,
) -> VerifierReview:
    """Ask whether the diff itself causes the claimed problem."""

    verifier = agent or create_verifier_agent(model_name, api_key)
    prompt = (
        f"<claim>\n{claim}\n</claim>\n"
        f"<review_context>\n{test_context}\n</review_context>\n"
        f"<diff_data>\n{diff_text}\n</diff_data>"
    )
    response = await verifier.arun(prompt, output_schema=VerifierVerdict)
    return parse_verifier_response(response)
