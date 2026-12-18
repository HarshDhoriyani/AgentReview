from app.ingestion.chunker import chunk_diff
from app.ingestion.diff_parser import DiffFile, DiffHunk, parse_unified_diff


def test_chunker_respects_budget_and_line_numbers() -> None:
    diff = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -10,2 +10,4 @@
 context
-old
+first
+second
 tail
"""
    files = parse_unified_diff(diff)
    chunks, truncated = chunk_diff(files, char_budget=20, max_chunks=40)

    assert chunks
    assert all(len(chunk.text) <= 40 for chunk in chunks)
    assert chunks[0].file_path == "app.py"
    assert chunks[0].line_start == 10
    assert chunks[0].line_end == 13
    assert truncated is False


def test_chunker_caps_chunks_and_flags_truncation() -> None:
    hunks = tuple(
        DiffHunk(
            old_start=index,
            old_count=1,
            new_start=index,
            new_count=1,
            lines=(" context",),
        )
        for index in range(1, 7)
    )
    files = [DiffFile("src/app.py", "modified", "src/app.py", hunks)]

    chunks, truncated = chunk_diff(files, char_budget=12000, max_chunks=3)

    assert len(chunks) == 3
    assert truncated is True


def test_source_files_are_prioritized_over_tests_and_docs() -> None:
    files = [
        DiffFile("README.md", "modified", "README.md", (
            DiffHunk(1, 1, 1, 1, ("+docs",)),
        )),
        DiffFile("tests/test_app.py", "modified", "tests/test_app.py", (
            DiffHunk(1, 1, 1, 1, ("+test",)),
        )),
        DiffFile("src/app.py", "modified", "src/app.py", (
            DiffHunk(1, 1, 1, 1, ("+code",)),
        )),
    ]

    chunks, _ = chunk_diff(files, max_chunks=2)

    assert [chunk.file_path for chunk in chunks] == ["src/app.py", "tests/test_app.py"]
