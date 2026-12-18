from dataclasses import dataclass

from app.ingestion.diff_parser import DiffFile


@dataclass(frozen=True)
class ReviewChunk:
    """A bounded review unit with current-file line coordinates."""

    file_path: str
    line_start: int
    line_end: int
    text: str


def chunk_diff(
    files: list[DiffFile],
    *,
    char_budget: int = 12000,
    max_chunks: int = 40,
    context_lines: int = 3,
) -> tuple[list[ReviewChunk], bool]:
    """Chunk files and hunks within a character budget, prioritizing source files."""

    ordered = sorted(files, key=lambda item: _priority(item.path))
    chunks: list[ReviewChunk] = []

    for diff_file in ordered:
        for hunk in diff_file.hunks:
            hunk_lines = list(hunk.lines)
            for piece in _split_hunk_lines(hunk_lines, char_budget):
                if not piece:
                    continue
                line_start = hunk.new_start
                line_end = hunk.new_start + max(hunk.new_count - 1, 0)
                text = "\n".join(_with_context(piece, context_lines))
                chunks.append(
                    ReviewChunk(
                        file_path=diff_file.path,
                        line_start=line_start,
                        line_end=line_end,
                        text=text,
                    )
                )

    truncated = len(chunks) > max_chunks
    return chunks[:max_chunks], truncated


def _split_hunk_lines(lines: list[str], char_budget: int) -> list[list[str]]:
    if char_budget < 1:
        return []

    pieces: list[list[str]] = []
    current: list[str] = []
    current_size = 0

    for line in lines:
        line_size = len(line) + 1
        if current and current_size + line_size > char_budget:
            pieces.append(current)
            current = []
            current_size = 0
        current.append(line)
        current_size += line_size

    if current:
        pieces.append(current)
    return pieces


def _with_context(lines: list[str], context_lines: int) -> list[str]:
    if context_lines <= 0:
        return lines
    start = max(0, len(lines) - context_lines)
    return lines[max(0, start - context_lines):] + lines


def _priority(path: str) -> int:
    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    if is_test_path(path):
        return 2
    if name.endswith((".md", ".rst", ".txt", ".json", ".yaml", ".yml")):
        return 3
    return 1


def is_test_path(path: str) -> bool:
    """Return whether a path conventionally identifies a test file."""

    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    return (
        "/tests/" in lower
        or "/test/" in lower
        or "/__tests__/" in lower
        or name.startswith("test_")
        or name.endswith((
            "_test.py",
            ".test.js",
            ".test.ts",
            ".test.tsx",
            ".spec.js",
            ".spec.ts",
            ".spec.tsx",
        ))
    )
