import re
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx


PR_URL_PATTERN = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)/?$"
)


@dataclass(frozen=True)
class PullRequestData:
    """Metadata and diff for a GitHub pull request."""

    title: str
    diff: str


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
        return PullRequestData(
            title=str(metadata.get("title", "")),
            diff=diff_response.text,
        )
    finally:
        if owns_client:
            await http.aclose()
