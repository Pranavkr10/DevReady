"""Unit tests for mapping profile fetch failures to API errors."""

from __future__ import annotations

import pytest

from app.api.errors import github_profile_error
from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ConfigurationError,
    ExternalAPIError,
    InvalidResponseError,
)
from app.services.github_profile_fetcher import GitHubProfileIncompleteError

NOW = 1_800_000_000.0


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (APINotFoundError("x", provider="GitHub", status_code=404), 404, "github_user_not_found"),
        (APIRateLimitError("x", provider="GitHub"), 429, "github_rate_limited"),
        (
            APIAuthenticationError("x", provider="GitHub", status_code=401),
            503,
            "github_unavailable",
        ),
        (ConfigurationError("GITHUB_TOKEN is not configured."), 503, "github_unavailable"),
        (APITimeoutError("x", provider="GitHub"), 504, "github_timeout"),
        (GitHubProfileIncompleteError(attempted=2, failed=2), 502, "github_profile_incomplete"),
        (InvalidResponseError("x", provider="GitHub"), 502, "github_upstream_error"),
        (ExternalAPIError("x", provider="GitHub", status_code=500), 502, "github_upstream_error"),
    ],
)
def test_error_mapping(error: Exception, status: int, code: str) -> None:
    mapped = github_profile_error(error, username="octo", now=NOW)

    assert mapped is not None
    assert (mapped.status_code, mapped.code) == (status, code)
    assert "x" != mapped.detail  # fixed text, never the upstream message


def test_unrelated_errors_are_not_mapped() -> None:
    assert github_profile_error(RuntimeError("bug"), username="octo") is None


def test_retry_after_prefers_the_retry_after_header() -> None:
    error = APIRateLimitError("x", provider="GitHub", retry_after=30, reset_at=int(NOW) + 600)

    mapped = github_profile_error(error, username="octo", now=NOW)

    assert mapped is not None and mapped.headers == {"Retry-After": "30"}


def test_retry_after_falls_back_to_the_reset_time() -> None:
    error = APIRateLimitError("x", provider="GitHub", reset_at=int(NOW) + 90)

    mapped = github_profile_error(error, username="octo", now=NOW + 0.5)

    assert mapped is not None and mapped.headers == {"Retry-After": "90"}


def test_retry_after_is_at_least_one_second_once_the_reset_has_passed() -> None:
    error = APIRateLimitError("x", provider="GitHub", reset_at=int(NOW) - 10)

    mapped = github_profile_error(error, username="octo", now=NOW)

    assert mapped is not None and mapped.headers == {"Retry-After": "1"}


def test_no_retry_after_without_a_hint() -> None:
    mapped = github_profile_error(APIRateLimitError("x", provider="GitHub"), username="o", now=NOW)

    assert mapped is not None and mapped.headers is None
