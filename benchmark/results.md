# Benchmark results

Reviewer: AgentReview `3c9453f` (branch `feat/verifier`) for verifier-on runs, and `3183836` (branch `benchmark/results`) for baseline runs

Benchmark repo: `HarshDhoriyani/code-review-benchmark`

Answer key: the "Planted issues" table below

## Configuration

| Setting | Baseline | Verifier on |
| --- | --- | --- |
| Specialist model | `openai/gpt-oss-120b` | `openai/gpt-oss-120b` |
| Lead model | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` |
| Concurrency | `1` | `1` |
| Chunk char budget | `12000` | `12000` |
| Max chunks | `40` | `40` |
| Prompt version | `v1.5` | `v1.6` |
| `VERIFIER_ENABLED` | not set (off) | `true` |

Matching rule: a finding counts as a hit when it has the same category as a planted issue and its line range overlaps the planted line. Each planted issue can be matched by only one finding. A second finding on the same planted line counts as a false positive, not a hit.

Metrics:
- Recall = planted issues found / planted issues
- Precision = true findings / all reported findings
- False positives = reported findings that match no planted issue, including duplicates
- Filtered = candidates removed by grounding, the verifier, or the lead step

Scoring rule: a generic best-practice claim (authorization, input validation, tests, resource handling) that isn't caused by a change in the diff counts as a false positive. A claim about a shared-state design choice counts as borderline and is marked as such.

## Planted issues (answer key)

| ID | Case | File | Lines | Category | Description |
| --- | --- | --- | --- | --- | --- |
| sqli-delete-user | buggy-feature | app.py | 10 | security | SQL injection in delete_user |
| off-by-one-first-k | buggy-feature | app.py | 14 | bug | Off-by-one in first_k_scores |
| last-n-zero-no-test | buggy-feature | app.py | 18 | test | last_n changed for n == 0, no test |
| (none) | clean-feature | — | — | — | No planted issues |
| off-by-one-paginate | buggy-inventory | inventory.py | 19 | bug | Page includes one extra item |
| inverted-stock-check | buggy-inventory | inventory.py | 27 | bug | Comparison inverted, allows overdraw |
| mutable-default-tags | buggy-inventory | inventory.py | 32–34 | bug | Shared default list |
| sql-injection-search | buggy-inventory | inventory.py | 45 | security | f-string query in search_by_name |
| (none) | clean-inventory | — | — | — | No planted issues |

## Summary

| Case | Run | Verifier | Planted | Found | Reported | False positives | Filtered | Reviewer failures |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| buggy-feature (PR #1) | 1 | off | 3 | 3 | 4 | 1 | 3 | none |
| buggy-feature (PR #1) | 2 | off | 3 | 3 | 4 | 1 | 2 | none |
| buggy-feature (PR #1) | 3 | off | 3 | 3 | 3 | 0 | 3 | none |
| clean-feature (PR #2) | 1 | off | 0 | 0 | 0 | 0 | 0 | none |
| clean-feature (PR #2) | 2 | off | 0 | 0 | 1 | 1 | 0 | none |
| clean-feature (PR #2) | 3 | off | 0 | 0 | 0 | 0 | 0 | none |
| buggy-inventory | 1 | off | 4 | 4 | 4 | 0 | 5 | none |
| buggy-inventory | 2 | off | 4 | 4 | 4 | 0 | 5 | none |
| buggy-inventory | 3 | off | 4 | 4 | 4 | 0 | 7 | none |
| clean-inventory | 1 | off | 0 | 0 | 3 | 3 | 0 | none |
| clean-inventory | 2 | off | 0 | 0 | 1 | 1 (borderline) | 5 | none |
| clean-inventory | 3 | off | 0 | 0 | 0 | 0 | 0 | none |
| buggy-feature (PR #1) | 1 | on | 3 | 3 | 4 | 1 | 3 | none |
| buggy-feature (PR #1) | 2 | on | 3 | 3 | 5 | 2 | 2 | none |
| buggy-feature (PR #1) | 3 | on | 3 | 3 | 4 | 1 | 5 | none |
| clean-feature (PR #2) | 1 | on | 0 | 0 | 0 | 0 | 0 | none |
| clean-feature (PR #2) | 2 | on | 0 | 0 | 0 | 0 | 1 | none |
| clean-feature (PR #2) | 3 | on | 0 | 0 | 0 | 0 | 0 | none |
| buggy-inventory | 1 | on | 4 | 4 | 4 | 0 | 4 | none (see notes) |
| buggy-inventory | 2 | on | 4 | 4 | 4 | 0 | 4 | test reviewer |
| buggy-inventory | 3 | on | 4 | 4 | 4 | 0 | 4 | none |
| clean-inventory | 1 | on | 0 | 0 | 0 | 0 | 0 | none |
| clean-inventory | 2 | on | 0 | 0 | 0 | 0 | 1 | none |
| clean-inventory | 3 | on | 0 | 0 | 0 | 0 | 0 | none |

Totals, baseline (verifier off):
- buggy-feature: recall 3/3 in every run. Precision 75%, 75%, 100%.
- clean-feature: 1 false positive across 3 runs.
- buggy-inventory: recall 4/4 in every run. Precision 100%.
- clean-inventory: 4 false positives across 3 runs.

Totals, verifier on:
- buggy-feature: recall 3/3 in every run. Precision 75%, 60%, 75%. Worse than baseline.
- clean-feature: 0 false positives across 3 runs. Better than baseline.
- buggy-inventory: recall 4/4 in every run, with one category mismatch (see notes). Precision 100%.
- clean-inventory: 0 false positives across 3 runs. Better than baseline.

## Run details

### Baseline (verifier off)

#### buggy-feature (PR #1), runs 1–3

Run 1: Date `2026-12-25`, input 4,410, output 2,791, raw 7. Hits: SQL injection (10), off-by-one (14), last_n test gap (18). False positive: missing authorization check in `delete_user` (9).

Run 2: Date `2026-12-25`, input 4,251, output 3,067, raw 6. Hits: SQL injection (10), off-by-one (14), last_n test gap (18). False positive: missing authorization check in `delete_user` (9).

Run 3: Date `2026-12-25`, input 4,841, output 2,438, raw 7. Hits: SQL injection (10), off-by-one (14), last_n test gap (18). No false positives.

#### clean-feature (PR #2), runs 1–3

Run 1: Date `2026-12-25`, input 2,997, output 572, raw 0. No findings.

Run 2: Date `2026-12-25`, input 3,344, output 901, raw 1. False positive: missing authorization check in `get_user` (4). The PR only adds a docstring to `get_user`, so the claim is not caused by the diff.

Run 3: Date `2026-12-25`, input 3,366, output 625, raw 0. No findings.

#### buggy-inventory, runs 1–3

Run 1: Date `2026-12-27`, input 5,634, output 2,901, raw 9, filtered 5. Hits: all four planted issues (45, 27, 19, 32–34).

Run 2: Date `2026-12-27`, input 7,285, output 2,881, raw 9, filtered 5. Hits: all four planted issues (45, 27, 19, 32–34).

Run 3: Date `2026-12-27`, input 6,111, output 3,245, raw 11, filtered 7. Hits: all four planted issues (27, 45, 19, 32–34).

#### clean-inventory, runs 1–3

Run 1: Date `2026-12-27`, input 5,225, output 1,706, raw 3. False positives: cursor not explicitly closed in `search_by_name` (44); no tests added for new functions (14); no validation of `term` in `search_by_name` (46).

Run 2: Date `2026-12-27`, input 7,086, output 2,718, raw 6, filtered 5. Borderline false positive: `make_item` may share the caller's `tags` list (34).

Run 3: Date `2026-12-27`, input 4,608, output 1,182, raw 0. No findings.

### Verifier on (prompt v1.6, `VERIFIER_ENABLED=true`)

#### buggy-feature (PR #1), runs 1–3

Run 1: Date `2025-12-28`, input 9,892, output 4,867, raw 7, filtered 3. Hits: SQL injection (10), off-by-one (14), last_n test gap (18). False positives: missing authorization check in `delete_user`, reported at line 10 (generic advice, and a second security finding on the same planted line).

Run 2: Date `2025-12-28`, input 10,366, output 4,821, raw 7, filtered 2. Hits: SQL injection (10), off-by-one (14, under the bug category), last_n test gap (18). False positives: "new `delete_user` lacks test coverage" (10, generic), and a duplicate off-by-one reported as "test" at line 14 (wrong category, so it can't match).

Run 3: Date `2025-12-28`, input 11,404, output 5,931, raw 9, filtered 5. Hits: SQL injection (10), off-by-one (14), last_n test gap (18). False positive: "`first_k_scores` added without test coverage" (13, generic).

#### clean-feature (PR #2), runs 1–3

Run 1: Date `2025-12-28`, input 2,997, output 665, raw 0. No findings.

Run 2: Date `2025-12-28`, input 4,064, output 987, raw 1, filtered 1. No findings reported.

Run 3: Date `2025-12-28`, input 2,997, output 632, raw 0. No findings.

#### buggy-inventory, runs 1–3

Run 1: Date `2025-12-28`, input 13,830, output 5,222, raw 10, filtered 4. Hits: SQL injection (45), stock check (27), off-by-one (19), mutable default (32–34). Category mismatch: the mutable default is labeled "security" but the planted issue is "bug." Counted as found, and flagged here.

Run 2: Date `2025-12-28`, tokens unavailable, raw 8, filtered 4. Hits: stock check (27), SQL injection (45), off-by-one (19), mutable default (32–34, bug). The test reviewer failed, so token totals are unavailable. Security and bug results are valid.

Run 3: Date `2025-12-28`, input 15,109, output 4,975, raw 8, filtered 4. Hits: stock check (27), SQL injection (45), off-by-one (19), mutable default (32–34, bug).

#### clean-inventory, runs 1–3

Run 1: Date `2025-12-28`, input 4,608, output 1,048, raw 0. No findings.

Run 2: Date `2025-12-28`, input 7,400, output 2,028, raw 1, filtered 1. No findings reported.

Run 3: Date `2025-12-28`, input 4,608, output 1,250, raw 0. No findings.

## Earlier runs (not counted)

- buggy-feature runs A and B: reported wrong line numbers (for example, the SQL injection at `app.py:14-15`). These were run against a stale Streamlit server. Excluded.
- buggy-feature run C: aborted by a Gemini 503 error. Excluded.

## Notes

- Every case has at least three runs in both modes. Report recall and precision as ranges when you summarize.
- Restart Streamlit before every benchmark session so the server does not keep old code.
- Verifier results: clean cases went from 4 false positives to 0 (clean-inventory) and from 1 to 0 (clean-feature). Planted bugs were all still found. Buggy-feature precision dropped from 75–100% to 60–75%.
- Cause of the buggy-feature drop: the test-gap rule in prompt v1.6 is too broad. "New code has no tests" reads as "a behavior change with no test," so the verifier says yes. The next prompt version should limit the test-gap rule to changes to existing behavior.
- Matching rule issue: a second security finding on the same line as a planted issue is counted as a hit under the current wording. It's now counted as a false positive, and the rule should be one-to-one.
- Category issue: the mutable default was labeled "security" in buggy-inventory run 1. Decide whether to accept category mismatches, and record each case the same way.
- Do not change the prompt in place. Any change needs a new prompt version and a new set of runs, recorded separately.
- Verify findings by hand against the diff. The grounding step confirms the quoted text exists in the diff, not that the claim is true.