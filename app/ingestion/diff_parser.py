import re
from dataclasses import dataclass
from typing import Literal


FileStatus = Literal["added", "modified", "deleted", "renamed"]


@dataclass(frozen=True)
class DiffHunk:
    """One unified-diff hunk with current-file line information."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class DiffFile:
    """One parsed file from a unified diff."""

    path: str
    status: FileStatus
    old_path: str | None
    hunks: tuple[DiffHunk, ...]


DEFAULT_SKIP_FILES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "poetry.lock",
        "yarn.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "Pipfile.lock",
        "composer.lock",
    }
)

_FILE_HEADER = re.compile(r"^diff --git a/(.+) b/(.+)$")
_HUNK_HEADER = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))?"
    r" \+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@"
)


def parse_unified_diff(
    diff: str,
    *,
    skip_files: frozenset[str] = DEFAULT_SKIP_FILES,
    skip_generated: bool = True,
) -> list[DiffFile]:
    """Parse a unified diff and omit binary, lock, and generated files."""

    parsed: list[DiffFile] = []
    current_path: str | None = None
    old_path: str | None = None
    status: FileStatus = "modified"
    hunks: list[DiffHunk] = []
    hunk_lines: list[str] | None = None
    hunk_header: re.Match[str] | None = None
    is_binary = False

    def flush_hunk() -> None:
        nonlocal hunk_lines, hunk_header
        if hunk_header is not None and hunk_lines is not None:
            hunks.append(
                DiffHunk(
                    old_start=int(hunk_header.group("old_start")),
                    old_count=int(hunk_header.group("old_count") or 1),
                    new_start=int(hunk_header.group("new_start")),
                    new_count=int(hunk_header.group("new_count") or 1),
                    lines=tuple(hunk_lines),
                )
            )
        hunk_lines = None
        hunk_header = None

    def flush_file() -> None:
        nonlocal hunks, current_path, old_path, is_binary
        if current_path is not None:
            flush_hunk()
            if not is_binary and not _should_skip(current_path, skip_files, skip_generated):
                parsed.append(DiffFile(current_path, status, old_path, tuple(hunks)))
        hunks = []
        old_path = None
        is_binary = False

    lines = diff.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        header = _FILE_HEADER.match(line)
        if header:
            flush_file()
            old_path = header.group(1)
            current_path = header.group(2)
            status = "modified"
            index += 1
            continue

        if current_path is not None and line.startswith("new file mode"):
            status = "added"
        elif current_path is not None and line.startswith("deleted file mode"):
            status = "deleted"
        elif current_path is not None and line.startswith("rename from "):
            old_path = line.removeprefix("rename from ")
            status = "renamed"
        elif current_path is not None and line.startswith("rename to "):
            current_path = line.removeprefix("rename to ")
            status = "renamed"
        elif line == "GIT binary patch" or "Binary files " in line:
            is_binary = True
        else:
            hunk_match = _HUNK_HEADER.match(line)
            if hunk_match:
                flush_hunk()
                hunk_header = hunk_match
                hunk_lines = []
            elif hunk_lines is not None:
                hunk_lines.append(line)
        index += 1

    flush_file()
    return parsed


def _should_skip(path: str, skip_files: frozenset[str], skip_generated: bool) -> bool:
    name = path.rsplit("/", 1)[-1]
    if name in skip_files:
        return True
    if skip_generated:
        lowered = path.lower()
        return (
            lowered.endswith((".min.js", ".min.css"))
            or "/generated/" in lowered
            or "/dist/" in lowered
            or "/build/" in lowered
            or lowered.endswith(".pb.go")
        )
    return False
