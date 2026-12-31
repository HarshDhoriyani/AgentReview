"""Accept a specialist claim only if its evidence is real changed code.

The model's line numbers are not trusted. The evidence quote is searched in
the numbered changed lines, and the finding's location is set from where the
quote actually occurs.
"""

from app.ingestion.chunker import ReviewChunk
from app.models.schemas import Finding, SpecialistFinding

MIN_EVIDENCE_CHARS = 6


def ground_findings(
    findings: list[SpecialistFinding],
    chunks: list[ReviewChunk],
    *,
    complete_files: set[str],
) -> tuple[list[Finding], int]:
    """Return (grounded findings, number rejected)."""

    accepted: list[Finding] = []
    rejected = 0
    for claim in findings:
        located = _locate(claim, chunks)
        if located is None:
            rejected += 1
            continue
        path, line = located
        if claim.needs_full_file and path not in complete_files:
            rejected += 1  # depends on code the reviewer never saw
            continue
        accepted.append(Finding(
            file=path,
            line_start=line,
            line_end=line,
            category=claim.category,
            severity=claim.severity,
            confidence=claim.confidence,
            title=claim.title,
            explanation=claim.explanation,
            suggested_fix=claim.suggested_fix,
        ))
    return accepted, rejected


def _needle(evidence: str) -> str | None:
    text = evidence.strip()
    if text.startswith("+"):
        text = text[1:].strip()
    if len(text) < MIN_EVIDENCE_CHARS:
        return None  # too short to identify one line reliably
    return text


def _locate(claim: SpecialistFinding, chunks: list[ReviewChunk]) -> tuple[str, int] | None:
    """Find the changed line(s) containing the evidence; return (file, line)."""

    needle = _needle(claim.evidence)
    if needle is None:
        return None
    hits: list[tuple[str, int]] = []
    for chunk in chunks:
        for line in chunk.lines:
            if line.sign == "+" and line.number is not None and needle in line.content:
                hits.append((chunk.file_path, line.number))
    if not hits:
        return None

    files = {path for path, _ in hits}
    if claim.file in files:
        candidates = [hit for hit in hits if hit[0] == claim.file]
    elif len(files) == 1:
        candidates = hits  # file name wrong, but the evidence identifies it
    else:
        return None  # ambiguous: same quote in several files
    return min(candidates, key=lambda hit: abs(hit[1] - claim.line_start))
