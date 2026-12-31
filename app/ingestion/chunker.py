from dataclasses import dataclass

from app.ingestion.diff_parser import DiffFile, DiffHunk


@dataclass(frozen=True)
class NumberedLine:
    """One diff line. number is the new-file line number, None for removed lines."""

    number: int | None
    sign: str  # "+", "-", or " "
    content: str


@dataclass(frozen=True)
class ReviewChunk:
    """A bounded review unit. Every line knows its current-file line number."""

    file_path: str
    line_start: int
    line_end: int
    lines: tuple[NumberedLine, ...]

    @property
    def text(self) -> str:
        return render_lines(self.lines)


def annotate_hunk(hunk: DiffHunk) -> list[NumberedLine]:
    """Assign new-file line numbers to each diff line."""

    number = hunk.new_start
    result: list[NumberedLine] = []
    for raw in hunk.lines:
        if raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        if raw[:1] in ("+", "-", " "):
            sign, content = raw[0], raw[1:]
        else:
            sign, content = " ", raw
        if sign == "-":
            result.append(NumberedLine(None, "-", content))
        else:
            result.append(NumberedLine(number, sign, content))
            number += 1
    return result


def render_lines(lines: tuple[NumberedLine, ...] | list[NumberedLine]) -> str:
    """Render as '<line number> <sign><code>'. Removed lines have a blank number."""

    rows = []
    for line in lines:
        label = f"{line.number:>6}" if line.number is not None else " " * 6
        rows.append(f"{label} {line.sign}{line.content}")
    return "\n".join(rows)


def chunk_diff(
    files: list[DiffFile],
    *,
    char_budget: int = 12000,
    max_chunks: int = 40,
) -> tuple[list[ReviewChunk], bool]:
    """Split hunks into size-bounded chunks, source files first."""

    ordered = sorted(files, key=lambda item: _priority(item.path))
    chunks: list[ReviewChunk] = []
    for diff_file in ordered:
        for hunk in diff_file.hunks:
            for piece in _split(annotate_hunk(hunk), char_budget):
                chunks.append(_make_chunk(diff_file.path, hunk, piece))
    return chunks[:max_chunks], len(chunks) > max_chunks


def _make_chunk(path: str, hunk: DiffHunk, piece: list[NumberedLine]) -> ReviewChunk:
    numbered = [line.number for line in piece if line.number is not None]
    if numbered:
        start, end = numbered[0], numbered[-1]
    else:  # deletion-only piece: anchor to where the hunk sits
        start = end = hunk.new_start
    return ReviewChunk(file_path=path, line_start=start, line_end=end, lines=tuple(piece))


def _split(lines: list[NumberedLine], budget: int) -> list[list[NumberedLine]]:
    pieces: list[list[NumberedLine]] = []
    current: list[NumberedLine] = []
    size = 0
    for line in lines:
        cost = len(line.content) + 12
        if current and size + cost > budget:
            pieces.append(current)
            current, size = [], 0
        current.append(line)
        size += cost
    if current:
        pieces.append(current)
    return pieces


def _priority(path: str) -> int:
    name = path.lower().rsplit("/", 1)[-1]
    if is_test_path(path):
        return 2
    if name.endswith((".md", ".rst", ".txt", ".json", ".yaml", ".yml")):
        return 3
    return 1


def is_test_path(path: str) -> bool:
    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    return (
        any(part in {"tests", "test", "__tests__"} for part in lower.split("/")[:-1])
        or name.startswith("test_")
        or name.endswith((
            "_test.py", "_test.go", ".test.js", ".test.jsx", ".test.ts", ".test.tsx",
            ".spec.js", ".spec.jsx", ".spec.ts", ".spec.tsx",
        ))
    )
