from app.agents.lead_agent import create_lead_agent
from app.models.schemas import LeadMerge


def test_lead_agent_uses_the_structured_merge_schema() -> None:
    agent = create_lead_agent("test-model", "test-key")

    assert agent.output_schema is LeadMerge
