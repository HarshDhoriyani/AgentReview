# AgentReview v1.9 live benchmark

On January 1, 2027, v1.9 correctly classified the zero-input test gap in all three rounds. Inventory detection varied enough to keep overall recall below the 95% target. All six clean reviews returned zero findings.

## All 12 v1.9 reviews

| Round | Feature hits | Inventory hits | Clean findings | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3/3 | 2/4 | 0 | 100% | 71.4% | 83.3% |
| 2 | 3/3 | 4/4 | 0 | 100% | 100% | 100% |
| 3 | 3/3 | 1/4 | 0 | 80% | 57.1% | 66.7% |
| Total | 9/9 | 7/12 | 0 | 94.1% | 76.2% | 84.2% |

The 17 findings produced 16 strict matches, one false positive and five misses across 21 planted issue occurrences. Successful reviews consumed 82,073 input and 32,427 output tokens (114,500 total). All 12 saved reviews completed without reviewer failures or truncation.

### What the reviewers found

- In [round one](live-v1.9/1-buggy-feature-v1.9.json), [round two](live-v1.9/2-buggy-feature-v1.9.json) and [round three](live-v1.9/3-buggy-feature-v1.9.json), the reviewer identified the missing regression test at `app.py:18`. Each review recognized that `last_n([1, 2, 3], 0)` now returns `[]` where it previously returned the full list. All three also detected the unsafe delete query and the out-of-bounds index.
- The inverted stock check was detected every time. The pagination error at `inventory.py:19` and the shared default list at lines 32–34 appeared only in [round two](live-v1.9/2-buggy-inventory-v1.9.json). Their absence from [round one](live-v1.9/1-buggy-inventory-v1.9.json) and [round three](live-v1.9/3-buggy-inventory-v1.9.json) accounts for four misses. Final results alone cannot show which review stage lost these issues.
- All three inventory reviews identified SQL injection at line 45. Round three assigned `bug` instead of `security`, accounting for the remaining miss and the sole false positive. The issue itself was real.
- Scoring measures detection and classification. It does not validate every explanation. Both round-two SQL findings used multiple-statement examples. A local check with two harmless SELECT statements confirmed that Python's SQLite `execute` rejects multiple statements in one call. The underlying interpolation risks still warrant parameterized queries.

## Matched comparison

The [earlier runs](paired.md) include one complete round and a second buggy-feature trial. For a like-for-like comparison, this table uses only those five cases and trial numbers per version. They contain ten planted issue occurrences. The extra feature trial gives that case more weight.

| Version | Hits | False positives | Misses | Precision | Recall | F1 | Input tokens | Output tokens | Total tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| v1.7 | 9 | 1 | 1 | 90% | 90% | 90% | 40,906 | 14,059 | 54,965 |
| v1.8 | 8 | 2 | 2 | 80% | 80% | 80% | 38,554 | 14,986 | 53,540 |
| v1.9 | 8 | 0 | 2 | 100% | 80% | 88.9% | 36,659 | 15,265 | 51,924 |

On these trials, v1.9 identified the missing regression test twice, compared with once for v1.7 and zero times for v1.8. All three versions stayed quiet on both clean diffs. The first v1.9 inventory review missed the pagination error and shared default list. These two misses offset the improvement in test classification. The small sample and use of historical baselines limit conclusions about future performance.

## Method

The [raw v1.9 results](live-v1.9/) use the frozen Python sources from branch revision `f19f1ab`, checked against the working tree before the run. The [runner](run_paired.py) uses the four pinned fixture commits against `96177e2` in the sibling code-review-benchmark repository. Settings match the historical runs with Groq `openai/gpt-oss-120b`, Google `gemini-3.1-flash-lite`, verifier enabled, concurrency one, 12,000 characters per chunk, 40 chunks maximum, and no full-file context.

The [scorer](score_paired.py) uses the [answer key](results.md#planted-issues-answer-key). Each finding must match the file, category and overlapping line range of an unmatched planted issue. Wrong categories count as both a false positive and a miss. Scores pool counts across the selected reviews. Tokens include successful reviews only, excluding probes and discarded attempts.

The initial sandbox connection failure and a rate-limited inventory attempt were excluded. After the latter, a temporary benchmark wrapper spaced Groq calls at least 19 seconds apart within each review. The runner paused 25 seconds between reviews. The scoring used the first complete successful result for each case and trial.
