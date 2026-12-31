"""Run paired live reviews from the project root. Resume by reusing the output directory."""
import asyncio
import io
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT.parent / "code-review-benchmark"
CASES = {"buggy-feature": "472e8e8", "buggy-inventory": "94bfc29",
         "clean-feature": "bf5d64b", "clean-inventory": "2dbf35e"}


async def review(source, case, output):
    sys.path.insert(0, source)
    from app.agents.pipeline import run_review
    from app.config import Settings
    from app.ingestion.chunker import chunk_diff
    from app.ingestion.diff_parser import parse_unified_diff

    logging.basicConfig(level=logging.WARNING)
    settings = Settings(database_url="sqlite:///:memory:", verifier_enabled=True,
                        concurrency=1, max_chunks=40, chunk_char_budget=12000)
    diff = subprocess.check_output(
        ["git", "diff", "--no-ext-diff", "96177e2..." + CASES[case]],
        cwd=FIXTURES, text=True, encoding="utf8")
    files = parse_unified_diff(diff)
    chunks, truncated = chunk_diff(files)
    assert chunks and not truncated
    result = await run_review(diff, files, chunks, settings=settings, source_label=case)
    print(result.prompt_version, case, "failed", result.reviewers_failed,
          [(f.category, f.line_start, f.title) for f in result.findings], flush=True)
    if result.reviewers_failed:
        raise SystemExit(1)
    Path(output).write_text(result.model_dump_json(indent=2), encoding="utf8")


def paired(out):
    sys.path.insert(0, str(ROOT))
    from app.agents.prompts import PROMPT_VERSION

    out.mkdir(parents=True, exist_ok=True)
    if any(path.stem.split("-")[-1] not in {"v1.7", PROMPT_VERSION}
           for path in out.glob("*.json")):
        raise ValueError("Choose a fresh directory for this prompt version")
    with tempfile.TemporaryDirectory() as baseline:
        archive = subprocess.check_output(
            ["git", "archive", "--format=zip", "621e994", "app"], cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            z.extractall(baseline)
        for trial in range(1, 4):
            for i, case in enumerate(CASES):
                versions = [("v1.7", baseline), (PROMPT_VERSION, ROOT)]
                if (trial + i) % 2 == 0:
                    versions.reverse()
                for version, source in versions:
                    target = out / f"{trial}-{case}-{version}.json"
                    if not target.exists():
                        print(target.name, flush=True)
                        code = subprocess.call([sys.executable, __file__, source, case, target], cwd=ROOT)
                        if code:
                            raise SystemExit(code)
                        time.sleep(25)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    if len(sys.argv) == 2:
        paired(Path(sys.argv[1]).resolve())
    else:
        asyncio.run(review(*sys.argv[1:]))
