# Live comparison of v1.7 and v1.8

**Partial results.** Groq reached its 100-request daily limit after five matched pairs. Ten of 24 planned reviews completed successfully. Round one covers all four cases. Only buggy-feature completed in round two, so the pooled scores give it extra weight. Round three has no results. No failed, truncated or unmatched reviews are scored.

| Sample | Version | Hits | False positives | Misses | Precision | Recall | Input + output tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Complete round only | v1.7 | 7 | 0 | 0 | 100% | 100% | 39,598 |
| Complete round only | v1.8 | 6 | 1 | 1 | 85.7% | 85.7% | 40,569 |
| All five pairs | v1.7 | 9 | 1 | 1 | 90% | 90% | 54,965 |
| All five pairs | v1.8 | 8 | 2 | 2 | 80% | 80% | 53,540 |

| Case | Round | v1.7 hits / planted | v1.8 hits / planted | Extra findings v1.7 / v1.8 |
| --- | ---: | ---: | ---: | ---: |
| buggy-feature | 1 | 3/3 | 2/3 | 0 / 1 |
| buggy-inventory | 1 | 4/4 | 4/4 | 0 / 0 |
| clean-feature | 1 | No findings | No findings | 0 / 0 |
| clean-inventory | 1 | No findings | No findings | 0 / 0 |
| buggy-feature | 2 | 2/3 | 2/3 | 1 / 1 |

Both versions matched every planted security and correctness issue. The difference comes from one review of `app.py:18`. For zero, `last_n` now returns an empty list where it used to return the whole list. The diff establishes the behavior change but supplies no contract requiring the old result. The [answer key](results.md#planted-issues-answer-key) expects a test gap. Only v1.7 in round one requested a regression test. The other three reports called the change a bug, each counting as one false positive and one miss under strict category matching.

I checked the [saved findings](paired/) against the diffs. A hit indicates the correct issue, file, category and overlapping line, counted once. It does not validate every detail. For example, v1.8's first inventory review incorrectly says equal stock is rejected, even though the condition uses strict less-than. Its first feature review also assumes unauthenticated access without evidence. With one full round, the results do not establish a reliable version difference.

## Reproduction

The runner compared Git commit `621e994` against the v1.8 working tree, preserved in `1dbd597`. It alternates which version runs first. Both use Groq `openai/gpt-oss-120b`, Google `gemini-3.1-flash-lite`, verifier enabled, concurrency 1, 12,000 characters per chunk, 40 chunks maximum, pasted diffs and no full-file context. Review storage is in memory. The saved token counts cover successful runs only.

These results use v1.8. The runner now reads the working tree's prompt version and rejects folders from other comparisons. Use a fresh folder such as `benchmark/paired-v1.9` for both commands when testing v1.9. Only resume the original folder with the v1.8 working tree.

Run from the project root with the same model settings and sibling checkout of `HarshDhoriyani/code-review-benchmark`. The runner pins the fixture commits, skips saved JSON files and stops on reviewer failures. The scorer uses complete pairs only.

```powershell
.venv/Scripts/python.exe benchmark/run_paired.py benchmark/paired
.venv/Scripts/python.exe benchmark/score_paired.py benchmark/paired
```
