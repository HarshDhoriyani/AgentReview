import asyncio
from types import SimpleNamespace

import pytest

from app.agents import pipeline
from app.models.schemas import ReviewResult, ReviewerFailure
from benchmark import run_paired as runner


def result(case="buggy-feature"):
    return ReviewResult(source_label=case, summary="ok", models_used={}, prompt_version="v1.9")


def test_quota_checkpoint_survives_restart(tmp_path, monkeypatch):
    clock = [1000]
    monkeypatch.setattr(runner.time, "time", lambda: clock[0])
    runner.save_cooldown(tmp_path, 864)
    clock[0] += 60
    with pytest.raises(SystemExit) as paused:
        runner.quota_wait(tmp_path, 803)
    assert paused.value.code == 75
    sleeps = []
    monkeypatch.setattr(runner.time, "sleep", sleeps.append)
    assert runner.quota_wait(tmp_path, 900) == 96
    assert sleeps == [804]
    assert runner.quota_wait(tmp_path, 0) == 0


def test_runner_resumes_only_missing_reviews(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(runner.time, "sleep", lambda _: None)

    def fake_trial(source, case, target, interval):
        calls.append(target.name)
        if len(calls) == 2:
            runner.save_cooldown(tmp_path, 864)
            return 75
        runner.atomic_write(target, result(case).model_dump_json())
        return 0

    monkeypatch.setattr(runner, "run_trial", fake_trial)
    with pytest.raises(SystemExit) as paused:
        runner.paired(tmp_path, current_only=True)
    assert paused.value.code == 75
    with pytest.raises(SystemExit):
        runner.paired(tmp_path, current_only=True)
    assert len(calls) == 2
    runner.paired(tmp_path, current_only=True, wait_seconds=900)
    runner.paired(tmp_path, current_only=True)
    assert calls[1] == calls[2]
    assert len(calls) == 13
    assert len(set(calls)) == 12
    assert len(list(tmp_path.glob("*.json"))) == 12


@pytest.mark.parametrize("bad", ["{", result("clean-feature").model_dump_json(),
                                result().model_copy(update={"truncated": True}).model_dump_json()])
def test_bad_results_are_neither_skipped_nor_overwritten(tmp_path, bad):
    path = tmp_path / "trial.json"
    path.write_text(bad)
    with pytest.raises(ValueError, match="saved trial"):
        runner.completed(path, "v1.9", "buggy-feature")
    assert path.read_text() == bad


def test_worker_records_quota_without_saving_partial_review(tmp_path, monkeypatch):
    async def limited(*args, **kwargs):
        return result().model_copy(update={
            "reviewers_failed": ["verifier"],
            "reviewer_failures": {"verifier": ReviewerFailure(
                provider="Groq", reason="rate_limit", retry_after_seconds=61,
            )},
        })

    diff = "diff --git a/app.py b/app.py\n@@ -1 +1 @@\n-old()\n+new()"
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *args, **kwargs: diff)
    monkeypatch.setattr(pipeline, "run_review", limited)
    target = tmp_path / "trial.json"
    with pytest.raises(SystemExit) as paused:
        asyncio.run(runner.review(runner.ROOT, "buggy-feature", target))
    assert paused.value.code == 75
    assert not target.exists()
    assert (tmp_path / ".benchmark-retry").exists()


def test_archived_worker_rate_limit_is_resumable(tmp_path, monkeypatch):
    failed = SimpleNamespace(returncode=1, stdout="", stderr="429 rate limit. Try again in 14m24s.")
    monkeypatch.setattr(runner.subprocess, "run", lambda *args, **kwargs: failed)
    assert runner.run_trial("archive", "buggy-feature", tmp_path / "trial.json", 0) == 75
    assert (tmp_path / ".benchmark-retry").exists()
