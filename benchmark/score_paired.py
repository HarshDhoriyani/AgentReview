"""Score successful paired runs against the planted issues in results.md."""
import json
from pathlib import Path
import sys

KEY = {
    "buggy-feature": [("app.py", "security", 10, 10), ("app.py", "bug", 14, 14),
                      ("app.py", "test", 18, 18)],
    "buggy-inventory": [("inventory.py", "bug", 19, 19), ("inventory.py", "bug", 27, 27),
                        ("inventory.py", "bug", 32, 34), ("inventory.py", "security", 45, 45)],
    "clean-feature": [], "clean-inventory": [],
}


def score(result):
    remaining = KEY[result["source_label"]].copy()
    extras = []
    for f in result["findings"]:
        for issue in remaining:
            path, category, start, end = issue
            if (f["file"] == path and f["category"] == category
                    and f["line_start"] <= end and f["line_end"] >= start):
                remaining.remove(issue)
                break
        else:
            extras.append((f["line_start"], f["title"]))
    return len(result["findings"]) - len(extras), extras, remaining


def summarize(folder):
    versions = sorted({path.stem.split("-")[-1] for path in folder.glob("*.json")})
    if len(versions) != 2:
        raise ValueError("Use a results folder with exactly two prompt versions")
    for version in versions:
        total_tp = total_fp = total_fn = total_tokens = 0
        for trial in range(1, 4):
            tp = fp = fn = tokens = 0
            for case in KEY:
                if not all((folder / f"{trial}-{case}-{v}.json").exists() for v in versions):
                    continue
                path = folder / f"{trial}-{case}-{version}.json"
                result = json.loads(path.read_text(encoding="utf8"))
                assert result["prompt_version"] == version and result["source_label"] == case
                assert not result["truncated"] and not result["reviewers_failed"]
                hits, extras, missed = score(result)
                print(path.name, hits, "extra", extras, "missed", missed)
                tp += hits
                fp += len(extras)
                fn += len(missed)
                tokens += result["tokens_in"] + result["tokens_out"]
            total_tp += tp
            total_fp += fp
            total_fn += fn
            total_tokens += tokens
        print(version, "TP", total_tp, "FP", total_fp, "FN", total_fn, "tokens", total_tokens)
        if total_tp + total_fp:
            print(f"Precision {total_tp / (total_tp + total_fp):.1%}")
        if total_tp + total_fn:
            print(f"Recall {total_tp / (total_tp + total_fn):.1%}")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    summarize(Path(sys.argv[1]))
