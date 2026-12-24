from app.ingestion.chunker import chunk_diff
from app.ingestion.diff_parser import DiffFile, DiffHunk


def test_chunk_cap_flags_truncation():
    hunks = tuple(
        DiffHunk(old_start=i, old_count=1, new_start=i, new_count=1, lines=(" context",))
        for i in range(1, 7)
    )
    files = [DiffFile("src/app.py", "modified", "src/app.py", hunks)]

    chunks, truncated = chunk_diff(files, char_budget=12000, max_chunks=3)

    assert len(chunks) == 3
    assert truncated is True


def test_source_files_are_prioritized_over_tests_and_docs():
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