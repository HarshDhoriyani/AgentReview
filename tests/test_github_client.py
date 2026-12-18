import asyncio
import json

import httpx
import pytest

from app.ingestion.github_client import (
    GitHubClientError,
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

    async def run() -> object:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_pull_request(
                "https://github.com/owner/repo/pull/123",
                client=client,
            )

    result = asyncio.run(run())
    assert result.title == "Fix bug"
    assert result.diff.startswith("diff --git")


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
