# Benchmark results

Reviewer: AgentReview `1c7c232` (branch `benchmark/results`) 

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
| clean-feature (PR #2) | 2 | 0 | 0 | 0 | 0 | 0 | none |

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
| Missing authorization check in `delete_user` | `app.py:9-9` | security | False positive (generic advice, not in the diff) |

Missed: none.

### clean-feature (PR #2), run 1

Date: `2026-12-25`
Input tokens: 2,997 · Output tokens: 572 · Cost: unavailable
Raw specialist findings: 0
Reported findings: 0

Result: correct. No findings were reported and nothing was filtered.

## Earlier runs (not counted)

- buggy-feature runs A and B: reported wrong line numbers (for example, the SQL injection at `app.py:14-15`). These were run against a stale Streamlit server. Excluded from the summary.
- buggy-feature run C: aborted by a Gemini 503 error. Excluded.

## Notes

- One run of each case is not enough for a stable score. Repeat each case at least 3 times and report the range.
- The off-by-one was missed in one earlier run, so recall is not yet confirmed.
- Restart Streamlit before every benchmark session so the server does not keep old code.
- Verify findings by hand against the diff. The grounding step confirms the quoted text exists in the diff, not that the claim is true.