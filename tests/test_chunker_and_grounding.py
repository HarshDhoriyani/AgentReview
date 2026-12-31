from app.ingestion.chunker import chunk_diff
from app.ingestion.diff_parser import parse_unified_diff
from app.ingestion.grounding import ground_findings
from app.models.schemas import SpecialistFinding

DIFF = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -10,3 +10,4 @@
 def handler(request):
-    return old_value()
+    query = f"SELECT * FROM users WHERE id={request.args['id']}"
+    return run(query)
 pass
"""


def _claim(file="app.py", line=10, evidence="", needs_full_file=False) -> SpecialistFinding:
    return SpecialistFinding(
        file=file,
        line_start=line,
        line_end=line,
        category="security",
        severity="high",
        confidence=0.9,
        title="SQL injection",
        explanation="User input is interpolated into SQL.",
        evidence=evidence,
        needs_full_file=needs_full_file,
    )


def _chunks():
    chunks, truncated = chunk_diff(parse_unified_diff(DIFF))
    assert truncated is False
    return chunks


def test_new_line_numbers_skip_removed_lines():
    chunk = _chunks()[0]
    numbers = [line.number for line in chunk.lines]
    assert numbers == [10, None, 11, 12, 13]
    assert chunk.line_start == 10 and chunk.line_end == 13


def test_context_is_not_duplicated():
    chunk = _chunks()[0]
    assert len(chunk.lines) == 5
    assert chunk.text.count("pass") == 1


def test_rendered_text_shows_line_numbers():
    assert "    11 +    query" in _chunks()[0].text


def test_correct_evidence_is_grounded_and_wrong_line_is_corrected():
    claim = _claim(line=99, evidence="return run(query)")
    accepted, rejected = ground_findings([claim], _chunks(), complete_files=set())
    assert rejected == 0
    assert accepted[0].line_start == 12 and accepted[0].line_end == 12


def test_evidence_on_removed_line_is_rejected():
    claim = _claim(evidence="return old_value()")
    accepted, rejected = ground_findings([claim], _chunks(), complete_files=set())
    assert accepted == [] and rejected == 1


def test_unchanged_context_cannot_anchor_a_finding():
    claim = _claim(evidence="def handler(request):")
    assert ground_findings([claim], _chunks(), complete_files=set()) == ([], 1)


def test_quote_not_in_diff_is_rejected():
    claim = _claim(evidence="os.system(user_cmd)")
    accepted, rejected = ground_findings([claim], _chunks(), complete_files=set())
    assert accepted == [] and rejected == 1


def test_too_short_evidence_is_rejected():
    claim = _claim(evidence="pass")
    accepted, rejected = ground_findings([claim], _chunks(), complete_files=set())
    assert accepted == [] and rejected == 1


def test_wrong_file_name_is_fixed_when_evidence_is_unique():
    claim = _claim(file="src/wrong.py", evidence="return run(query)")
    accepted, _ = ground_findings([claim], _chunks(), complete_files=set())
    assert accepted[0].file == "app.py"


def test_file_wide_claim_rejected_without_full_file_context():
    claim = _claim(evidence="return run(query)", needs_full_file=True)
    accepted, rejected = ground_findings([claim], _chunks(), complete_files=set())
    assert accepted == [] and rejected == 1


def test_file_wide_claim_accepted_with_full_file_context():
    claim = _claim(evidence="return run(query)", needs_full_file=True)
    accepted, _ = ground_findings([claim], _chunks(), complete_files={"app.py"})
    assert len(accepted) == 1
