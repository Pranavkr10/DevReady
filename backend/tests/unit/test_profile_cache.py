"""Unit tests for the pure GitHub profile cache rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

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
from app.services.profile_cache import (
    CacheDecision,
    DataSource,
    decide_cache_action,
    is_stale_fallback_eligible,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=15)


def _decide(last: datetime | None, *, force: bool = False, ttl: timedelta = TTL) -> CacheDecision:
    return decide_cache_action(last, now=NOW, ttl=ttl, force_refresh=force)


# --- decide_cache_action -----------------------------------------------------


def test_missing_snapshot_requires_fetch() -> None:
    decision = _decide(None)
    assert decision is CacheDecision.REFETCH_MISSING
    assert decision.should_fetch


def test_cache_hit_within_ttl() -> None:
    for age in (timedelta(0), timedelta(minutes=5), TTL - timedelta(microseconds=1)):
        decision = _decide(NOW - age)
        assert decision is CacheDecision.USE_CACHE, age
        assert not decision.should_fetch


def test_cache_expires_exactly_at_ttl_and_after() -> None:
    assert _decide(NOW - TTL) is CacheDecision.REFETCH_EXPIRED
    assert _decide(NOW - TTL - timedelta(seconds=1)) is CacheDecision.REFETCH_EXPIRED
    assert _decide(NOW - timedelta(days=30)) is CacheDecision.REFETCH_EXPIRED


def test_force_refresh_wins_over_fresh_and_missing_cache() -> None:
    assert _decide(NOW, force=True) is CacheDecision.REFETCH_FORCED
    assert _decide(None, force=True) is CacheDecision.REFETCH_FORCED


def test_future_timestamp_is_not_trusted() -> None:
    assert _decide(NOW + timedelta(seconds=1)) is CacheDecision.REFETCH_EXPIRED


def test_zero_ttl_disables_cache() -> None:
    assert _decide(NOW, ttl=timedelta(0)) is CacheDecision.REFETCH_EXPIRED


def test_other_timezones_compare_by_instant() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    five_minutes_ago_in_ist = (NOW - timedelta(minutes=5)).astimezone(ist)
    assert _decide(five_minutes_ago_in_ist) is CacheDecision.USE_CACHE


def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        decide_cache_action(None, now=NOW, ttl=timedelta(minutes=-1))
    with pytest.raises(ValueError):
        decide_cache_action(None, now=NOW.replace(tzinfo=None), ttl=TTL)
    with pytest.raises(ValueError):
        decide_cache_action(NOW.replace(tzinfo=None), now=NOW, ttl=TTL)


# --- is_stale_fallback_eligible ----------------------------------------------


@pytest.mark.parametrize(
    "exc",
    [
        APIRateLimitError("primary", provider="GitHub", status_code=403, reset_at=1),
        APIRateLimitError("secondary", provider="GitHub", status_code=403, retry_after=60),
        APIRateLimitError("429", provider="GitHub", status_code=429),
        APITimeoutError("slow", provider="GitHub"),
        ExternalAPIError("network", provider="GitHub", status_code=None),
        ExternalAPIError("server", provider="GitHub", status_code=500),
        ExternalAPIError("gateway", provider="GitHub", status_code=502),
        ExternalAPIError("unavailable", provider="GitHub", status_code=503),
        GitHubProfileIncompleteError(attempted=10, failed=6),
    ],
    ids=lambda e: f"{type(e).__name__}-{getattr(e, 'status_code', None)}",
)
def test_temporary_upstream_failures_allow_stale_fallback(exc: BaseException) -> None:
    assert is_stale_fallback_eligible(exc) is True


@pytest.mark.parametrize(
    "exc",
    [
        APINotFoundError("user not found", provider="GitHub", status_code=404),
        APIAuthenticationError("bad token", provider="GitHub", status_code=401),
        InvalidResponseError("garbage", provider="GitHub", status_code=200),
        InvalidResponseError("garbage", provider="GitHub", status_code=500),
        ExternalAPIError("forbidden", provider="GitHub", status_code=403),
        ExternalAPIError("legal", provider="GitHub", status_code=451),
        ExternalAPIError("bad request", provider="GitHub", status_code=422),
        ConfigurationError("missing token"),
        ValueError("bad username"),
        RuntimeError("bug"),
    ],
    ids=lambda e: f"{type(e).__name__}-{getattr(e, 'status_code', None)}",
)
def test_other_failures_never_use_stale_fallback(exc: BaseException) -> None:
    assert is_stale_fallback_eligible(exc) is False


def test_user_not_found_never_falls_back_even_with_5xx_like_status() -> None:
    # Defensive: classification is by type first, so a NotFound is never eligible.
    exc = APINotFoundError("odd", provider="GitHub", status_code=500)
    assert is_stale_fallback_eligible(exc) is False


def test_data_source_values_are_stable_strings() -> None:
    assert [s.value for s in DataSource] == ["fresh_fetch", "fresh_cache", "stale_cache"]
    assert [d.value for d in CacheDecision] == [
        "use_cache",
        "refetch_missing",
        "refetch_expired",
        "refetch_forced",
    ]
