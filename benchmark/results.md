# Benchmark results

Reviewer: AgentReview `9fc5157` (branch `benchmark/results`) 

Benchmark repo: `HarshDhoriyani/code-review-benchmark`

Answer key: `the "Planted issues" table below`

## Configuration

| Setting | Value |
| --- | --- |
| Specialist model | `openai/gpt-oss-120b` |
| Lead model | `gemini-3.1-flash-lite` |
| Concurrency | `1` |
| Chunk char budget | `12000` |
| Max chunks | `40` |
| Prompt version | `v1.5` |

Matching rule: a finding counts as a hit when it has the same category as a planted issue and its line range overlaps the planted line.

Metrics:
- Recall = planted issues found / planted issues
- Precision = true findings / all reported findings
- False positives = reported findings that match no planted issue
- Filtered = candidates removed by grounding or the lead step

Scoring rule: a generic best-practice claim, such as "missing authorization check," that isn't caused by a change in the diff counts as a false positive.

## Planted issues (answer key)

| ID | Case | File | Lines | Category | Description |
| --- | --- | --- | --- | --- | --- |
| sqli-delete-user | buggy-feature | app.py | 10 | security | SQL injection in delete_user |
| off-by-one-first-k | buggy-feature | app.py | 14 | bug | Off-by-one in first_k_scores |
| last-n-zero-no-test | buggy-feature | app.py | 18 | test | last_n changed for n == 0, no test |
| (none) | clean-feature | — | — | — | No planted issues |

## Summary

| Case | Run | Planted | Found | Reported | False positives | Filtered | Reviewer failures |
| --- | --- | --- | --- | --- | --- | --- | --- |
| buggy-feature (PR #1) | 1 | 3 | 3 | 4 | 1 | 3 | none |
| buggy-feature (PR #1) | 2 | 3 | 3 | 4 | 1 | 2 | none |
| buggy-feature (PR #1) | 3 | 3 | 3 | 3 | 0 | 3 | none |
| clean-feature (PR #2) | 1 | 0 | 0 | 0 | 0 | 0 | none |
| clean-feature (PR #2) | 2 | 0 | 0 | 1 | 1 | 0 | none |
| clean-feature (PR #2) | 3 | 0 | 0 | 0 | 0 | 0 | none |

Totals:
- buggy-feature: recall 3/3 in every run. Precision 75%, 75%, 100%.
- clean-feature: 1 false positive across 4 runs (run 3).
- The single recurring false positive is the generic "missing authorization check" claim. It appeared in buggy runs 1 and 2 and in clean run 3.

## Run details

### buggy-feature (PR #1), run 1

Date: `2026-12-25`
Input tokens: 4,410 · Output tokens: 2,791 · Cost: unavailable
Raw specialist findings: 7

| Finding | File:lines | Category | Result |
| --- | --- | --- | --- |
| SQL injection in `delete_user` | `app.py:10-10` | security | Hit (planted #1) |
| Off-by-one in `first_k_scores` | `app.py:14-14` | bug | Hit (planted #2) |
| Behavior change in `last_n` with no test | `app.py:18-18` | test | Hit (planted #3) |
| Missing authorization check in `delete_user` | `app.py:9-9` | security | False positive (generic advice) |

Missed: none.

### buggy-feature (PR #1), run 2

Date: `2026-12-25`
Input tokens: 4,251 · Output tokens: 3,067 · Cost: unavailable
Raw specialist findings: 6

| Finding | File:lines | Category | Result |
| --- | --- | --- | --- |
| SQL injection in `delete_user` | `app.py:10-10` | security | Hit (planted #1) |
| Missing authorization check in `delete_user` | `app.py:9-9` | security | False positive (generic advice) |
| Off-by-one in `first_k_scores` | `app.py:14-14` | bug | Hit (planted #2) |
| Behavior change in `last_n` with no test | `app.py:18-18` | test | Hit (planted #3) |

Missed: none.

### buggy-feature (PR #1), run 3

Date: `2026-12-25`
Input tokens: 4,841 · Output tokens: 2,438 · Cost: unavailable
Raw specialist findings: 7

| Finding | File:lines | Category | Result |
| --- | --- | --- | --- |
| SQL injection in `delete_user` | `app.py:10-10` | security | Hit (planted #1) |
| Off-by-one in `first_k_scores` | `app.py:14-14` | bug | Hit (planted #2) |
| Behavior change in `last_n` with no test | `app.py:18-18` | test | Hit (planted #3) |

Missed: none. The missing-authorization claim did not appear in this run.

### clean-feature (PR #2), run 1

Date: `2026-12-25`
Input tokens: 2,997 · Output tokens: 572 · Cost: unavailable
Raw specialist findings: 0
Reported findings: 0

Result: correct. No findings were reported and nothing was filtered.

### clean-feature (PR #2), run 2

Date: `2026-12-25`
Input tokens: 3,344 · Output tokens: 901 · Cost: unavailable
Raw specialist findings: 1
Reported findings: 1

| Finding | File:lines | Category | Result |
| --- | --- | --- | --- |
| Missing authorization check in `get_user` | `app.py:4-4` | security | False positive (generic advice) |

Result: one false positive. The PR only adds a docstring to `get_user`, so the claim is not caused by the diff.

### clean-feature (PR #2), run 3

Date: `2026-12-25`
Input tokens: 3,366 · Output tokens: 625 · Cost: unavailable
Raw specialist findings: 0
Reported findings: 0

Result: correct.

## Earlier runs (not counted)

- buggy-feature runs A and B: reported wrong line numbers (for example, the SQL injection at `app.py:14-15`). These were run against a stale Streamlit server. Excluded from the summary.
- buggy-feature run C: aborted by a Gemini 503 error. Excluded.

## Notes

- Repeat each case at least 3 times and report the range. Current counts: buggy-feature 3 runs, clean-feature 3 runs.
- The off-by-one was missed in one earlier run that used a stale server. All valid runs found it.
- Restart Streamlit before every benchmark session so the server does not keep old code.
- The generic "missing authorization" claim is the main false-positive pattern. A verifier step that checks whether a claim is caused by the diff should remove it.
- Verify findings by hand against the diff. The grounding step confirms the quoted text exists in the diff, not that the claim is true.