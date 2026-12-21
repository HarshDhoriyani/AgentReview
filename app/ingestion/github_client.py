import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote

import httpx


MAX_CONTEXT_FILES = 8
MAX_FILE_CONTEXT_BYTES = 16_384
MAX_TOTAL_CONTEXT_BYTES = 65_536
CONTEXT_FILE_SUFFIXES = frozenset(
    {
        ".c", ".cc", ".cpp", ".cs", ".css", ".go", ".h", ".hpp",
        ".html", ".java", ".js", ".jsx", ".json", ".kt",
        ".php", ".py", ".rb", ".rs", ".sh", ".sql", ".toml", ".ts",
        ".tsx", ".txt", ".yaml", ".yml",
    }
)
CONTEXT_SKIP_NAMES = frozenset(
    {
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
        "package-lock.json",
        "pipfile.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "readme.txt",
        "yarn.lock",
    }
)

PR_URL_PATTERN = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)/?$"
)


@dataclass(frozen=True)
class PullRequestData:
    """Metadata and diff for a GitHub pull request."""

    title: str
    diff: str
    file_contexts: dict[str, str] = field(default_factory=dict)
    context_warnings: tuple[str, ...] = ()


class GitHubClientError(RuntimeError):
    """A clear, user-facing GitHub client error."""


def _forbidden_message(response: httpx.Response, action: str) -> str:
    """Explain a GitHub 403 using its rate-limit headers and response message."""

    try:
        body = response.json()
    except ValueError:
        body = {}
    api_message = body.get("message", "") if isinstance(body, dict) else ""
    api_message = str(api_message).strip()
    lowered_message = api_message.lower()
    remaining = response.headers.get("X-RateLimit-Remaining")

    if remaining == "0" or "rate limit" in lowered_message:
        reset = response.headers.get("X-RateLimit-Reset")
        reset_message = ""
        if reset and reset.isdigit():
            reset_at = datetime.fromtimestamp(int(reset), tz=timezone.utc)
            reset_message = f" It should reset at {reset_at:%Y-%m-%d %H:%M UTC}."
        return (
            f"GitHub API rate limit reached while {action}. Add a GitHub token "
            f"to the workspace .env file as GITHUB_TOKEN=... or wait for the "
            f"limit to reset.{reset_message}"
        )

    if api_message:
        detail = f" GitHub says: {api_message[:240]}"
    else:
        detail = ""
    return (
        f"GitHub denied access while {action} (403). For a private repository, "
        "ensure GITHUB_TOKEN in the workspace .env file can access it and has "
        "Pull requests: Read-only permission. Organization repositories may "
        f"require SSO authorization.{detail}"
    )


def parse_pr_url(url: str) -> tuple[str, str, int]:
    """Parse and validate an exact GitHub pull-request URL."""

    match = PR_URL_PATTERN.match(url.strip())
    if not match:
        raise GitHubClientError(
            "Invalid pull request URL. Use https://github.com/{owner}/{repo}/pull/{number}"
        )
    return match.group("owner"), match.group("repo"), int(match.group("number"))


async def fetch_pull_request(
    url: str,
    *,
    token: str = "",
    max_diff_bytes: int = 512000,
    timeout_seconds: float = 30.0,
    include_file_context: bool = False,
    max_context_files: int = MAX_CONTEXT_FILES,
    max_file_context_bytes: int = MAX_FILE_CONTEXT_BYTES,
    max_total_context_bytes: int = MAX_TOTAL_CONTEXT_BYTES,
    client: httpx.AsyncClient | None = None,
) -> PullRequestData:
    """Fetch PR metadata and unified diff from GitHub's REST API."""

    owner, repo, number = parse_pr_url(url)
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=timeout_seconds)
    try:
        try:
            metadata_response = await http.get(
                f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}",
                headers=headers,
            )
        except httpx.RequestError as error:
            raise GitHubClientError(
                f"Network error while contacting GitHub: {error}"
            ) from error

        if metadata_response.status_code == 404:
            raise GitHubClientError("Pull request or repository not found (404).")
        if metadata_response.status_code == 403:
            raise GitHubClientError(_forbidden_message(
                metadata_response,
                "fetching pull request metadata",
            ))
        if metadata_response.status_code >= 400:
            raise GitHubClientError(
                f"GitHub API returned HTTP {metadata_response.status_code}: "
                f"{metadata_response.text[:300]}"
            )

        metadata = metadata_response.json()
        diff_headers = dict(headers)
        diff_headers["Accept"] = "application/vnd.github.diff"
        try:
            diff_response = await http.get(
                f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}",
                headers=diff_headers,
            )
        except httpx.RequestError as error:
            raise GitHubClientError(
                f"Network error while fetching the pull request diff: {error}"
            ) from error

        if diff_response.status_code == 404:
            raise GitHubClientError("Pull request diff not found (404).")
        if diff_response.status_code == 403:
            raise GitHubClientError(_forbidden_message(
                diff_response,
                "fetching the pull request diff",
            ))
        if diff_response.status_code >= 400:
            raise GitHubClientError(
                f"GitHub diff request returned HTTP {diff_response.status_code}: "
                f"{diff_response.text[:300]}"
            )

        diff_bytes = diff_response.content
        if len(diff_bytes) > max_diff_bytes:
            raise GitHubClientError(
                f"Diff exceeds the configured limit of {max_diff_bytes} bytes "
                f"(received {len(diff_bytes)} bytes)."
            )
        file_contexts: dict[str, str] = {}
        context_warnings: tuple[str, ...] = ()
        if include_file_context:
            head = metadata.get("head")
            head_sha = head.get("sha") if isinstance(head, dict) else None
            if not isinstance(head_sha, str) or not head_sha:
                context_warnings = (
                    "GitHub did not provide the PR head commit; full-file context was unavailable.",
                )
            else:
                file_contexts, context_warnings = await _fetch_file_contexts(
                    http,
                    owner=owner,
                    repo=repo,
                    number=number,
                    head_sha=head_sha,
                    headers=headers,
                    max_files=max_context_files,
                    max_file_bytes=max_file_context_bytes,
                    max_total_bytes=max_total_context_bytes,
                )

        return PullRequestData(
            title=str(metadata.get("title", "")),
            diff=diff_response.text,
            file_contexts=file_contexts,
            context_warnings=context_warnings,
        )
    finally:
        if owns_client:
            await http.aclose()


async def _fetch_file_contexts(
    client: httpx.AsyncClient,
    *,
    owner: str,
    repo: str,
    number: int,
    head_sha: str,
    headers: dict[str, str],
    max_files: int,
    max_file_bytes: int,
    max_total_bytes: int,
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Fetch complete, bounded text contents for changed files at the PR head."""

    if max_files < 1 or max_file_bytes < 1 or max_total_bytes < 1:
        raise ValueError("File-context limits must be positive.")

    contexts: dict[str, str] = {}
    warnings: list[str] = []
    attempted: set[str] = set()
    total_bytes = 0
    page = 1
    limit_reached = False
    files_url = (
        f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}/files"
    )

    while len(attempted) < max_files:
        try:
            response = await client.get(
                files_url,
                headers=headers,
                params={"per_page": 100, "page": page},
            )
        except httpx.RequestError as error:
            warnings.append(
                f"Could not list changed PR files for full context: {error}"
            )
            break
        if response.status_code >= 400:
            if response.status_code == 403:
                warnings.append(_forbidden_message(response, "listing changed PR files"))
            else:
                warnings.append(
                    f"GitHub could not list changed PR files for full context "
                    f"(HTTP {response.status_code})."
                )
            break

        try:
            changed_files = response.json()
        except ValueError:
            warnings.append("GitHub returned invalid JSON for the changed-file list.")
            break
        if not isinstance(changed_files, list):
            warnings.append("GitHub returned an unexpected changed-file list.")
            break

        for item in changed_files:
            if not isinstance(item, dict):
                continue
            path = item.get("filename")
            status = item.get("status")
            if (
                not isinstance(path, str)
                or status == "removed"
                or not _is_context_candidate(path)
            ):
                continue
            if path in attempted:
                continue
            if len(attempted) >= max_files:
                limit_reached = True
                break
            attempted.add(path)

            content_url = (
                f"https://api.github.com/repos/{owner}/{repo}/contents/"
                f"{quote(path, safe='/')}"
            )
            content_headers = dict(headers)
            content_headers["Accept"] = "application/vnd.github.raw"
            try:
                content_response = await client.get(
                    content_url,
                    headers=content_headers,
                    params={"ref": head_sha},
                )
            except httpx.RequestError as error:
                warnings.append(f"Could not fetch full context for {path}: {error}")
                continue
            if content_response.status_code >= 400:
                if content_response.status_code == 403:
                    warnings.append(
                        _forbidden_message(
                            content_response,
                            f"fetching full context for {path}",
                        )
                    )
                    continue
                warnings.append(
                    f"Could not fetch full context for {path} "
                    f"(HTTP {content_response.status_code})."
                )
                continue

            content_bytes = content_response.content
            if len(content_bytes) > max_file_bytes:
                warnings.append(
                    f"Skipped {path}: full file exceeds the "
                    f"{max_file_bytes}-byte context limit."
                )
                continue
            if total_bytes + len(content_bytes) > max_total_bytes:
                warnings.append(
                    f"Stopped fetching full-file context at the "
                    f"{max_total_bytes}-byte total limit."
                )
                return contexts, tuple(warnings)
            try:
                content = content_bytes.decode("utf-8")
            except UnicodeDecodeError:
                warnings.append(f"Skipped {path}: file is not UTF-8 text.")
                continue
            contexts[path] = content
            total_bytes += len(content_bytes)

        if len(attempted) >= max_files and len(changed_files) >= 100:
            limit_reached = True
        if len(changed_files) < 100:
            break
        page += 1

    if limit_reached:
        warnings.append(
            f"Additional eligible files were not fetched because the full-file "
            f"context limit is {max_files} changed files."
        )
    if not contexts and not warnings:
        warnings.append("No eligible changed text files were available for full context.")
    return contexts, tuple(warnings)


def _is_context_candidate(path: str) -> bool:
    """Select likely source, test, and configuration files for optional context."""

    name = path.rsplit("/", 1)[-1].lower()
    lowered_path = path.lower()
    return (
        name not in CONTEXT_SKIP_NAMES
        and not name.endswith((".min.js", ".min.css"))
        and not any(
            segment in lowered_path
            for segment in ("/generated/", "/dist/", "/build/")
        )
        and "." in name
        and "." + name.rsplit(".", 1)[-1] in CONTEXT_FILE_SUFFIXES
    )
