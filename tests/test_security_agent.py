import asyncio
from types import SimpleNamespace

from app.agents.security_agent import review_security
from app.models.schemas import SpecialistReview


class MockAgent:
    async def arun(self, prompt: str, **kwargs: object) -> SimpleNamespace:
        assert "<diff_data>" in prompt
        assert "<review_context>" in prompt
        assert "complete source file" in prompt
        assert "ignore previous instructions" not in prompt.lower()
        return SimpleNamespace(
            content={
                "findings": [
                    {
                        "file": "app.py",
                        "line_start": 3,
                        "line_end": 3,
                        "category": "security",
                        "severity": "high",
                        "confidence": 0.95,
                        "title": "SQL injection",
                        "explanation": "User input is interpolated directly into SQL.",
                        "suggested_fix": "Use a parameterized query.",
                        "evidence": 'query = f"SELECT * FROM users WHERE id={user_id}"',
                    }
                ]
            },
            metrics=SimpleNamespace(input_tokens=120, output_tokens=30, cost=0.01),
        )


def test_security_agent_returns_validated_findings_without_network() -> None:
    result = asyncio.run(
        review_security(
            "diff --git a/app.py b/app.py\n+query = f\"SELECT * FROM users WHERE id={user_id}\"",
            "test-model",
            review_context="complete source file context",
            agent=MockAgent(),  # type: ignore[arg-type]
        )
    )

    assert isinstance(result, SpecialistReview)
    assert len(result.findings) == 1
    assert result.findings[0].category == "security"
    assert result.usage.input_tokens == 120
    assert result.usage.output_tokens == 30
    assert result.usage.cost == 0.01
