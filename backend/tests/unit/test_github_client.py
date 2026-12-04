"""Unit tests for GitHubClient: new Phase 5.1 methods and error classification."""

from __future__ import annotations

import base64

import httpx
import pytest

from app.clients.github_client import GitHubClient
from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ExternalAPIError,
    InvalidResponseError,
)


def _client(handler) -> GitHubClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GitHubClient("test-token", http_client=http)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _file_payload(text: str, *, size: int | None = None) -> dict:
    return {
        "type": "file",
        "size": len(text.encode("utf-8")) if size is None else size,
        "encoding": "base64",
        "content": _b64(text),
    }


# --- get_languages -----------------------------------------------------------


@pytest.mark.asyncio
async def test_get_languages_returns_byte_counts_and_drops_invalid_values() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"Python": 1200, "Shell": 30, "Bad": "x", "Neg": -1})

    async with _client(handler) as client:
        languages = await client.get_languages("octo", "api")

    assert seen == ["/repos/octo/api/languages"]
    assert languages == {"Python": 1200, "Shell": 30}


@pytest.mark.asyncio
async def test_get_languages_empty_repo_and_missing_repo() -> None:
    async with _client(lambda r: httpx.Response(200, json={})) as client:
        assert await client.get_languages("octo", "empty") == {}

    async with _client(lambda r: httpx.Response(404, json={"message": "Not Found"})) as client:
        with pytest.raises(APINotFoundError):
            await client.get_languages("octo", "gone")


@pytest.mark.asyncio
async def test_get_languages_rejects_non_object_payload() -> None:
    async with _client(lambda r: httpx.Response(200, json=["Python"])) as client:
        with pytest.raises(InvalidResponseError):
            await client.get_languages("octo", "api")


# --- get_file_text -----------------------------------------------------------


@pytest.mark.asyncio
async def test_get_file_text_decodes_file_from_contents_api() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=_file_payload("fastapi==0.1\n"))

    async with _client(handler) as client:
        text = await client.get_file_text("octo", "api", "requirements.txt", max_bytes=1024)

    assert text == "fastapi==0.1\n"
    assert seen == ["/repos/octo/api/contents/requirements.txt"]


@pytest.mark.asyncio
async def test_get_file_text_keeps_nested_path_separators() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=_file_payload("{}"))

    async with _client(handler) as client:
        await client.get_file_text("octo", "api", "web/package.json", max_bytes=1024)

    assert seen == ["/repos/octo/api/contents/web/package.json"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (404, {"message": "Not Found"}),
        (200, [{"type": "file", "name": "a.txt"}]),  # directory listing
        (200, {"type": "symlink", "target": "x"}),
        (200, {"type": "submodule"}),
        (200, {"type": "file", "size": 2_000_000, "encoding": "none", "content": ""}),
    ],
    ids=["missing", "directory", "symlink", "submodule", "over-1mb"],
)
async def test_get_file_text_returns_none_when_unavailable(status: int, payload: object) -> None:
    async with _client(lambda r: httpx.Response(status, json=payload)) as client:
        assert await client.get_file_text("octo", "api", "package.json", max_bytes=65536) is None


@pytest.mark.asyncio
async def test_get_file_text_enforces_size_cap_on_reported_and_decoded_size() -> None:
    big = "x" * 200
    async with _client(lambda r: httpx.Response(200, json=_file_payload(big))) as client:
        assert await client.get_file_text("octo", "api", "package.json", max_bytes=100) is None

    # Reported size lies (too small): decoded size is still checked.
    lying = _file_payload(big, size=10)
    async with _client(lambda r: httpx.Response(200, json=lying)) as client:
        assert await client.get_file_text("octo", "api", "package.json", max_bytes=100) is None


@pytest.mark.asyncio
async def test_get_file_text_invalid_base64_raises_invalid_response() -> None:
    payload = {"type": "file", "size": 4, "encoding": "base64", "content": "@@@@"}
    async with _client(lambda r: httpx.Response(200, json=payload)) as client:
        with pytest.raises(InvalidResponseError):
            await client.get_file_text("octo", "api", "package.json", max_bytes=1024)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["", "/etc/passwd", "../secret", "a/../b", "a//b", "./x"])
async def test_get_file_text_rejects_unsafe_paths_without_requesting(path: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_file_payload("x"))

    async with _client(handler) as client:
        with pytest.raises(ValueError):
            await client.get_file_text("octo", "api", path, max_bytes=1024)
    assert calls == []


@pytest.mark.asyncio
async def test_get_file_text_rejects_non_positive_max_bytes() -> None:
    async with _client(lambda r: httpx.Response(200, json={})) as client:
        with pytest.raises(ValueError):
            await client.get_file_text("octo", "api", "package.json", max_bytes=0)


# --- error classification (shared by all GitHub methods) ---------------------


@pytest.mark.asyncio
async def test_primary_rate_limit_carries_reset_and_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded for user."},
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000000"},
        )

    async with _client(handler) as client:
        with pytest.raises(APIRateLimitError) as info:
            await client.get_languages("octo", "api")
    assert info.value.reset_at == 1_800_000_000
    assert info.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message", "headers"),
    [
        (403, "You have exceeded a secondary rate limit.", {"Retry-After": "60"}),
        (403, "You have exceeded a secondary rate limit.", {}),
        (403, "You have triggered an abuse detection mechanism.", {}),
        (429, "Too Many Requests", {"Retry-After": "30"}),
    ],
    ids=["secondary-with-retry-after", "secondary-message-only", "abuse-detection", "http-429"],
)
async def test_secondary_rate_limits_classified_before_generic_403(
    status: int, message: str, headers: dict[str, str]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"message": message}, headers=headers)

    async with _client(handler) as client:
        with pytest.raises(APIRateLimitError) as info:
            await client.get_file_text("octo", "api", "package.json", max_bytes=1024)
    if "Retry-After" in headers:
        assert info.value.retry_after == int(headers["Retry-After"])


@pytest.mark.asyncio
async def test_plain_403_is_generic_external_error_not_rate_limit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Repository access blocked"})

    async with _client(handler) as client:
        with pytest.raises(ExternalAPIError) as info:
            await client.get_languages("octo", "api")
    assert not isinstance(info.value, APIRateLimitError)
    assert info.value.status_code == 403


@pytest.mark.asyncio
async def test_auth_server_error_and_timeout_mapping() -> None:
    async with _client(lambda r: httpx.Response(401, json={"message": "Bad credentials"})) as c:
        with pytest.raises(APIAuthenticationError):
            await c.get_languages("octo", "api")

    async with _client(lambda r: httpx.Response(502, json={"message": "Bad Gateway"})) as c:
        with pytest.raises(ExternalAPIError) as info:
            await c.get_readme("octo", "api")
    assert info.value.status_code == 502

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async with _client(timeout_handler) as c:
        with pytest.raises(APITimeoutError):
            await c.get_latest_commit("octo", "api")


@pytest.mark.asyncio
async def test_user_not_found_raises_not_found() -> None:
    async with _client(lambda r: httpx.Response(404, json={"message": "Not Found"})) as client:
        with pytest.raises(APINotFoundError):
            await client.get_user("no-such-user-xyz")


@pytest.mark.asyncio
async def test_token_is_sent_but_never_in_error_messages() -> None:
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(500, json={"message": "boom"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    async with GitHubClient("secret-token-123", http_client=http) as client:
        with pytest.raises(ExternalAPIError) as info:
            await client.get_languages("octo", "api")

    assert seen_auth == ["Bearer secret-token-123"]
    assert "secret-token-123" not in str(info.value)
