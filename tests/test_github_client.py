import asyncio
import json

import httpx
import pytest

from app.ingestion.github_client import (
    GitHubClientError,
    PullRequestData,
    fetch_pull_request,
    parse_pr_url,
)


def test_parse_pr_url() -> None:
    assert parse_pr_url("https://github.com/owner/repo/pull/123") == (
        "owner",
        "repo",
        123,
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo/pull/123",
        "https://github.com/owner/repo/issues/123",
        "https://gitlab.com/owner/repo/pull/123",
    ],
)
def test_invalid_pr_url(url: str) -> None:
    with pytest.raises(GitHubClientError):
        parse_pr_url(url)


def test_fetch_uses_diff_media_type_and_returns_metadata() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if "application/vnd.github.diff" in request.headers["accept"]:
            return httpx.Response(
                200,
                content=b"diff --git a/a.py b/a.py\n",
            )
        return httpx.Response(
            200,
            content=json.dumps({"title": "Fix bug"}).encode(),
        )

    async def run() -> PullRequestData:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    result = asyncio.run(run())
    assert result.title == "Fix bug"
    assert result.diff.startswith("diff --git")
    assert result.file_contexts == {}


def test_fetch_can_include_bounded_complete_changed_file_context() -> None:
    seen_content_request = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_content_request
        if request.url.path.endswith("/pulls/123/files"):
            return httpx.Response(
                200,
                json=[{"filename": "backend/routes/auth.js", "status": "modified"}],
            )
        if request.url.path.endswith("/contents/backend/routes/auth.js"):
            seen_content_request = True
            assert request.url.params["ref"] == "head-sha"
            assert request.headers["accept"] == "application/vnd.github.raw"
            return httpx.Response(200, content=b"const auth = true;\n")
        if "application/vnd.github.diff" in request.headers["accept"]:
            return httpx.Response(200, content=b"diff --git a/a.py b/a.py\n")
        return httpx.Response(
            200,
            json={"title": "Fix bug", "head": {"sha": "head-sha"}},
        )

    async def run() -> PullRequestData:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                include_file_context=True,
                client=client,
            )

    result = asyncio.run(run())
    assert seen_content_request is True
    assert result.file_contexts == {
        "backend/routes/auth.js": "const auth = true;\n",
    }
    assert result.context_warnings == ()


def test_fetch_skips_file_context_over_limit_without_truncating_it() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pulls/123/files"):
            return httpx.Response(
                200,
                json=[{"filename": "backend/routes/auth.js", "status": "modified"}],
            )
        if request.url.path.endswith("/contents/backend/routes/auth.js"):
            return httpx.Response(200, content=b"x" * 11)
        if "application/vnd.github.diff" in request.headers["accept"]:
            return httpx.Response(200, content=b"diff --git a/a.py b/a.py\n")
        return httpx.Response(
            200,
            json={"title": "Fix bug", "head": {"sha": "head-sha"}},
        )

    async def run() -> PullRequestData:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                include_file_context=True,
                max_file_context_bytes=10,
                client=client,
            )

    result = asyncio.run(run())
    assert result.file_contexts == {}
    assert result.context_warnings == (
        "Skipped backend/routes/auth.js: full file exceeds the 10-byte context limit.",
    )


def test_fetch_context_skips_ineligible_files_and_warns_when_capped() -> None:
    source_paths = [f"src/module_{index}.py" for index in range(9)]
    changed_files = [
        {"filename": "package-lock.json", "status": "modified"},
        {"filename": "src/generated/output.py", "status": "modified"},
        *({"filename": path, "status": "modified"} for path in source_paths),
    ]
    fetched_paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pulls/123/files"):
            return httpx.Response(200, json=changed_files)
        if "/contents/" in request.url.path:
            path = request.url.path.split("/contents/", 1)[1]
            fetched_paths.append(path)
            return httpx.Response(200, content=b"source = True\n")
        if "application/vnd.github.diff" in request.headers["accept"]:
            return httpx.Response(200, content=b"diff --git a/a.py b/a.py\n")
        return httpx.Response(
            200,
            json={"title": "Fix bug", "head": {"sha": "head-sha"}},
        )

    async def run() -> PullRequestData:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                include_file_context=True,
                max_context_files=8,
                client=client,
            )

    result = asyncio.run(run())
    assert fetched_paths == source_paths[:8]
    assert len(result.file_contexts) == 8
    assert result.context_warnings == (
        "Additional eligible files were not fetched because the full-file "
        "context limit is 8 changed files.",
    )


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (404, "404"),
        (403, "403"),
    ],
)
def test_fetch_handles_error_status(status: int, message: str) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="error")

    async def run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    with pytest.raises(GitHubClientError, match=message):
        asyncio.run(run())


def test_fetch_rejects_oversized_diff() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if "application/vnd.github.diff" in request.headers["accept"]:
            return httpx.Response(200, content=b"x" * 101)
        return httpx.Response(200, content=b'{"title":"Large PR"}')

    async def run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
                max_diff_bytes=100,
            )

    with pytest.raises(GitHubClientError, match="exceeds"):
        asyncio.run(run())


def test_fetch_handles_network_error() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    async def run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    with pytest.raises(GitHubClientError, match="Network error"):
        asyncio.run(run())


def test_rate_limit_403_explains_token_and_reset_time() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "1766000000",
            },
        )

    async def run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    with pytest.raises(GitHubClientError) as error:
        asyncio.run(run())
    assert "rate limit reached" in str(error.value)
    assert "GITHUB_TOKEN" in str(error.value)
    assert "reset at" in str(error.value)


def test_permission_403_includes_github_diagnostic() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": "Resource not accessible by personal access token"},
            headers={"X-RateLimit-Remaining": "4000"},
        )

    async def run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    with pytest.raises(GitHubClientError) as error:
        asyncio.run(run())
    assert "Pull requests: Read-only" in str(error.value)
    assert "Resource not accessible" in str(error.value)
