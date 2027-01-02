"""Run reproducible live reviews locally. Resume by reusing the output directory."""
import argparse
import asyncio
from datetime import datetime, timezone
import inspect
import io
import logging
import math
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
QUOTA_EXIT = 75


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8",
                                     delete=False) as handle:
        handle.write(content)
    Path(handle.name).replace(path)


def save_cooldown(folder, delay):
    deadline = time.time() + max(1, math.ceil(delay))
    atomic_write(folder / ".benchmark-retry", str(deadline))


def quota_wait(folder, budget):
    checkpoint = folder / ".benchmark-retry"
    if not checkpoint.exists():
        return budget
    deadline = float(checkpoint.read_text(encoding="utf8"))
    seconds = math.ceil(deadline - time.time())
    if seconds > 0:
        when = datetime.fromtimestamp(deadline, timezone.utc).isoformat(timespec="seconds")
        print(f"Quota cooldown until {when}. Resume with the same output directory.", flush=True)
        if seconds > budget:
            raise SystemExit(QUOTA_EXIT)
        time.sleep(seconds)
        budget -= seconds
    checkpoint.unlink(missing_ok=True)
    return budget


async def review(source, case, output, interval=0):
    # Import only after selecting the revision in this isolated worker.
    sys.path.insert(0, str(source))
    from app.agents.pipeline import run_review
    from app.config import Settings
    from app.ingestion.chunker import chunk_diff
    from app.ingestion.diff_parser import parse_unified_diff

    output = Path(output)
    if output.exists():
        raise FileExistsError(f"Refusing to replace an existing trial: {output}")
    quota_wait(output.parent, 0)
    logging.basicConfig(level=logging.WARNING)
    settings = Settings(database_url="sqlite:///:memory:", verifier_enabled=True,
                        concurrency=1, max_chunks=40, chunk_char_budget=12000)
    diff = subprocess.check_output(
        ["git", "diff", "--no-ext-diff", "96177e2..." + CASES[case]],
        cwd=FIXTURES, text=True, encoding="utf8")
    files = parse_unified_diff(diff)
    chunks, truncated = chunk_diff(files)
    if not chunks or truncated:
        raise ValueError(f"Incomplete fixture: {case}")
    kwargs = {}
    if "groq_interval_seconds" in inspect.signature(run_review).parameters:
        kwargs["groq_interval_seconds"] = interval
    result = await run_review(diff, files, chunks, settings=settings, source_label=case, **kwargs)
    print(result.prompt_version, case, "failed", result.reviewers_failed, flush=True)
    if result.reviewers_failed or result.truncated:
        failures = getattr(result, "reviewer_failures", {})
        waits = []
        for role, failure in failures.items():
            print(role, failure.describe(), flush=True)
            if failure.reason in {"daily_quota", "rate_limit"}:
                fallback = 86400 if failure.reason == "daily_quota" else 60
                waits.append(failure.retry_after_seconds or fallback)
        if waits and all(f.reason in {"daily_quota", "rate_limit"} for f in failures.values()):
            save_cooldown(output.parent, max(waits))
            raise SystemExit(QUOTA_EXIT)
        raise SystemExit(1)
    atomic_write(output, result.model_dump_json(indent=2))


def completed(path, version, case):
    """Never skip malformed or mismatched results, or overwrite them silently."""
    if not path.exists():
        return False
    from app.models.schemas import ReviewResult

    try:
        run = ReviewResult.model_validate_json(path.read_bytes())
    except ValueError:
        raise ValueError(f"Invalid saved trial {path}. Inspect it before resuming.") from None
    if (run.prompt_version != version or run.source_label != case
            or run.reviewers_failed or run.truncated):
        raise ValueError(f"Incomplete or mismatched saved trial: {path}")
    return True


def run_trial(source, case, target, interval):
    process = subprocess.run(
        [sys.executable, __file__, str(source), case, str(target), "--interval", str(interval)],
        cwd=ROOT, capture_output=True, text=True, errors="replace",
    )
    # Older revisions only log rate limits and discard the provider status.
    # Do not echo provider bodies, credentials or model output to the scheduler.
    if process.returncode == 1 and source != ROOT:
        from app.utils.retry import classify_error
        failure = classify_error(RuntimeError(process.stdout + "\n" + process.stderr))
        if failure.reason in {"rate_limit", "daily_quota"}:
            fallback = 86400 if failure.reason == "daily_quota" else 60
            save_cooldown(target.parent, failure.retry_after or fallback)
            return QUOTA_EXIT
    if process.returncode:
        for line in process.stdout.splitlines():
            if line.startswith(("security ", "bug ", "test ", "verifier ", "lead ", "v1.")):
                print(line, flush=True)
    return process.returncode


def paired(out, *, current_only=False, wait_seconds=0, interval=0):
    sys.path.insert(0, str(ROOT))
    from app.agents.prompts import PROMPT_VERSION

    out.mkdir(parents=True, exist_ok=True)
    allowed = {PROMPT_VERSION} if current_only else {"v1.7", PROMPT_VERSION}
    if any(path.stem.split("-")[-1] not in allowed for path in out.glob("*.json")):
        raise ValueError("Choose a fresh directory for this prompt version")
    with tempfile.TemporaryDirectory() as baseline:
        if not current_only:
            archive = subprocess.check_output(
                ["git", "archive", "--format=zip", "621e994", "app"], cwd=ROOT)
            with zipfile.ZipFile(io.BytesIO(archive)) as z:
                z.extractall(baseline)
        pending = []
        for trial in range(1, 4):
            for i, case in enumerate(CASES):
                versions = [(PROMPT_VERSION, ROOT)]
                if not current_only:
                    versions.insert(0, ("v1.7", baseline))
                if (trial + i) % 2 == 0:
                    versions.reverse()
                for version, source in versions:
                    target = out / f"{trial}-{case}-{version}.json"
                    if not completed(target, version, case):
                        pending.append((version, source, case, target))
        for index, (version, source, case, target) in enumerate(pending):
            if index:
                time.sleep(25)
            while True:
                wait_seconds = quota_wait(out, wait_seconds)
                print(target.name, flush=True)
                code = run_trial(source, case, target, interval)
                if code == QUOTA_EXIT and (out / ".benchmark-retry").exists():
                    continue
                if code or not completed(target, version, case):
                    print(f"Trial failed: {target.name}. No successful trial was recorded.")
                    raise SystemExit(code or 1)
                break
    print("All requested trials complete.")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Output directory, or source for a single trial")
    parser.add_argument("case", nargs="?", choices=CASES)
    parser.add_argument("output", nargs="?", type=Path)
    parser.add_argument("--current-only", action="store_true", help="Skip the historical baseline")
    parser.add_argument("--wait-seconds", type=int, default=0, help="Total automatic quota wait budget")
    parser.add_argument("--interval", type=int, default=0, help="Seconds between current Groq call starts")
    args = parser.parse_args()
    if min(args.interval, args.wait_seconds) < 0 or bool(args.case) != bool(args.output):
        parser.error("Use nonnegative delays and supply both case and output for a single trial")
    if args.case:
        asyncio.run(review(args.path.resolve(), args.case, args.output, args.interval))
    else:
        paired(args.path.resolve(), current_only=args.current_only,
               wait_seconds=args.wait_seconds, interval=args.interval)
