# Multi-agent Code Review

A Python and Streamlit application that reviews GitHub pull requests or pasted unified diffs. Security, bug, and test specialists analyze changes; a lead reviewer merges the findings. Findings are checked against changed-code evidence, and review history is stored locally.

## Features

- Review a GitHub pull request or paste a unified diff.
- Optionally fetch bounded complete contents of changed text files for stronger file-local reasoning.
- Run specialist reviews for security issues, bugs, and test gaps.
- Distinguish untested behavior changes from bugs. The bug reviewer must identify a failure or violated contract. A changed result alone can still warrant a regression test.
- Require each finding to quote an added line visible to its reviewer. Unchanged and removed lines provide context only.
- Share changed test hunks with the test reviewer. Suppress coverage claims on new files and when the diff or test context is truncated. Defects in changed tests remain eligible.
- Show how many candidates were filtered or merged, including duplicate and low-confidence reports.
- View findings by severity, then accept or dismiss them.
- Save review history and decisions in a local SQLite database.
- Display model usage, estimated cost, reviewer failures, and review truncation when available.

AI-generated findings can be incorrect or incomplete. Verify each finding against the source code and run the project's tests. For GitHub pull requests, you can optionally fetch up to eight eligible changed text files (16 KB per file, 64 KB total). This can help reviewers verify file-local claims such as declaration scope, but it does not provide repository-wide test coverage or authoritative dependency documentation. When full context is not available, claims that need it are filtered. Changed code and any opted-in full-file context are sent to the configured model providers; do not submit code unless that is allowed by your organization's policies.

## Requirements

- Python 3.12 (the development environment used for this project)
- A Groq API key for the specialist reviewers
- A Google AI API key for the lead reviewer
- A GitHub token is optional for public pull requests, but is recommended to increase API rate limits. It may also be needed to access private repositories.

## Setup

From the project directory, create and activate a virtual environment, then install the dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create a `.env` file in the project root and set your credentials:

```dotenv
GROQ_API_KEY=replace-with-your-groq-api-key
GOOGLE_API_KEY=replace-with-your-google-ai-api-key
GITHUB_TOKEN=replace-with-your-github-token
```

`GITHUB_TOKEN` can be left empty for public pull requests. Never commit `.env` or real credentials. The repository's `.gitignore` excludes `.env`.

Optional application settings and their defaults:

| Variable | Default | Description |
| --- | --- | --- |
| `SPECIALIST_MODEL` | `openai/gpt-oss-120b` | Groq model used by specialist reviewers |
| `LEAD_MODEL` | `gemini-3.1-flash-lite` | Google model used by the lead reviewer |
| `MAX_DIFF_BYTES` | `512000` | Maximum pull request diff size |
| `MAX_CHUNKS` | `40` | Maximum number of review chunks |
| `CHUNK_CHAR_BUDGET` | `12000` | Character budget for each diff chunk |
| `CONCURRENCY` | `1` | Maximum concurrent model calls |
| `DATABASE_URL` | `sqlite:///reviews.db` | SQLite database URL for review history |
| `LOG_LEVEL` | `INFO` | Application log level |
| `VERIFIER_ENABLED` | `false` | Set to true to check each candidate finding with a second model call |

## Run

Start the Streamlit application:

```powershell
python -m streamlit run .\app\main.py
```

Open the local URL printed by Streamlit. Select **GitHub pull request** and enter a pull request URL, or select **Paste a diff** and provide a unified diff.

## Provider failures and retries

The app retries temporary outages and short rate limits up to three attempts per call. It uses exponential backoff and honors longer provider hints. A daily quota error or a suggested delay over 60 seconds ends that call immediately. Authentication errors, exhausted rate limits and daily quotas stop queued calls to the same provider for that review. Requests already in flight can still finish.

Incomplete reviews show the affected reviewers, provider, failure type and any suggested wait. These details are saved in review history. An unavailable verifier leaves candidates unverified. If the lead fails, the app retains the grounded findings. Older reviews still load with their original reviewer names.

## Resume live benchmarks locally

Live trials use the configured API keys and consume quota. The pinned fixture commits must be available in a sibling checkout named `code-review-benchmark`. Use a dedicated directory for each revision and model configuration.

On Windows with PowerShell 7, the launcher locates this checkout, its virtual environment and its `.env` from the script path. It runs 12 current-version reviews by default. Relative output paths are resolved from the project root. Use the same command after an interruption.

```powershell
pwsh -NoProfile -File .\benchmark\resume.ps1 -OutputDirectory benchmark/local-run
```

The launcher spaces current Groq call starts by 19 seconds and allows 86,400 seconds of total quota waiting per invocation. Override with `-IntervalSeconds` or `-WaitSeconds`. Add `-IncludeBaseline` in a fresh directory to also run the archived v1.7 comparison. The archived code uses its original request pacing. A second launcher targeting the same folder cannot run concurrently.

For a local scheduler use the absolute script path on a machine with the checkout available. The script runs until completion, failure or the wait budget is exhausted. It does not install a scheduled task. The equivalent current-only command from the project root on any platform is

```sh
python benchmark/run_paired.py benchmark/local-run --current-only --interval 19 --wait-seconds 86400
```

The runner validates completed trials, saves each successful JSON file atomically and retries an interrupted trial from its beginning. If the provider gives no retry time, it uses 60 seconds for a short limit or 24 hours for a daily quota. When the wait exceeds the remaining budget, the runner records the next attempt time in `.benchmark-retry` and exits with code 75. Restarting early respects that deadline. The Python runner defaults to zero automatic wait. Inspect invalid or mismatched files before resuming. Non-quota failures stop the run.

## Tests

Run the test suite from the project root:

```powershell
python -m pytest
```

## Data and privacy

Review results and accept/dismiss decisions are stored in the SQLite database configured by `DATABASE_URL` (by default, `reviews.db`). The pull request diff or pasted diff is sent to Groq and Google model APIs to generate the review. Check those providers' terms and your organization's data-handling requirements before reviewing private or sensitive code.
