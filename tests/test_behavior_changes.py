import asyncio
import ast
from types import SimpleNamespace

import pytest
from agno.agent import Agent
from pydantic import ValidationError

from app.agents.pipeline import run_review
from app.config import Settings
from app.ingestion.chunker import chunk_diff
from app.ingestion.diff_parser import parse_unified_diff
from app.models import schemas


DIFF = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -17,2 +17,2 @@
 def last_n(items: list[int], n: int) -> list[int]:
-    return items[-n:]
+    return items[-n:] if n else []
"""

LOCATION = dict(
    file="app.py", line_start=18, line_end=18, severity="medium",
    evidence="return items[-n:] if n else []",
)
CHANGE = dict(
    **LOCATION, category="bug", confidence=0.99, basis="behavior_change_only",
    title="Changed semantics for zero",
    explanation="Existing callers may rely on getting the entire list for n=0.",
)
GAP = dict(
    **LOCATION, category="test", confidence=0.8, title="Untested zero boundary",
    explanation="For n=0 the full list became an empty list with no test change.",
    suggested_fix="assert last_n([1], 0) == []",
)


@pytest.mark.parametrize("scenario", ["gap", "no_gap", "contract"])
@pytest.mark.parametrize("verify", [False, True])
def test_last_n_review(monkeypatch, scenario, verify):
    diff = DIFF
    bug = CHANGE
    if scenario == "contract":
        diff = diff.replace("list[int]:", "list[int]:  # Zero must return all items.")
        bug = dict(CHANGE, basis="contract_violation", title="Zero violates contract",
                   explanation="For n=0 the documented full list is replaced by [].")
    expected = {"gap": ["test"], "no_gap": [], "contract": ["bug"]}[scenario]
    verified = []
    merged = []

    async def respond(self, prompt, *, output_schema):
        if output_schema is schemas.BugFindings:
            content = {"findings": [bug]}
        elif output_schema is schemas.TestFindings:
            assert "-    return items[-n:]" in prompt
            assert "+    return items[-n:] if n else []" in prompt
            content = output_schema(findings=[GAP] if scenario == "gap" else [])
        elif output_schema is schemas.VerifierVerdict:
            verified.append(prompt)
            content = {"verdict": "yes", "reason": "Supported by the diff."}
        elif output_schema is schemas.LeadMerge:
            candidates = ast.literal_eval(prompt)["candidates"]
            merged.extend(f["category"] for f in candidates)
            # Keep everything so an unsupported bug cannot hide behind a mock decision.
            content = {"keep_ids": [f["id"] for f in candidates],
                       "summary": candidates[0]["title"]}
        else:
            assert output_schema is schemas.SpecialistFindings
            content = {"findings": []}
        return SimpleNamespace(content=content)

    monkeypatch.setattr(Agent, "arun", respond)
    files = parse_unified_diff(diff)
    chunks, _ = chunk_diff(files)
    result = asyncio.run(run_review(
        diff, files, chunks,
        settings=Settings(_env_file=None, database_url="sqlite:///:memory:",
                          groq_api_key="test", google_api_key="test", verifier_enabled=verify),
    ))
    assert result.reviewers_failed == []
    assert merged == expected
    assert [f.category for f in result.findings] == expected
    assert result.unsupported_findings_filtered == int(scenario != "contract")
    assert len(verified) == (len(expected) if verify else 0)
    if verified:
        assert f"Category: {expected[0]}" in verified[0]
    if scenario == "gap":
        assert result.findings[0].line_start == 18
        assert result.findings[0].suggested_fix == GAP["suggested_fix"]
        assert result.summary == GAP["title"]


def test_specialist_schemas_require_bug_basis_and_test_category():
    with pytest.raises(ValidationError, match="basis"):
        schemas.BugFindings(findings=[dict(GAP, category="bug")])
    with pytest.raises(ValidationError, match="category"):
        schemas.TestFindings(findings=[dict(GAP, category="bug")])
