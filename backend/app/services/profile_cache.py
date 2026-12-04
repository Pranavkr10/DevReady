"""Pure caching rules for GitHub profile snapshots.

No database or HTTP access lives here. The analysis runner (Phase 5.4) asks these
functions two questions:

1. Given when the stored snapshot was fetched, should we use it or fetch again?
2. Given an error from a fresh fetch, may we fall back to the stored snapshot?

Fallback data is always labelled ``DataSource.STALE_CACHE`` by the caller and keeps
its original ``last_fetched_at``, so stale GitHub data is never presented as fresh.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum

from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ExternalAPIError,
    InvalidResponseError,
)
from app.services.github_profile_fetcher import GitHubProfileIncompleteError


class DataSource(StrEnum):
    """Where the GitHub data behind an analysis came from."""

    FRESH_FETCH = "fresh_fetch"
    """Fetched from GitHub during this request."""

    FRESH_CACHE = "fresh_cache"
    """Stored snapshot still within the cache TTL."""

    STALE_CACHE = "stale_cache"
    """Stored snapshot past its TTL, used because a fresh fetch failed."""


class CacheDecision(StrEnum):
    """What to do with the stored snapshot for a profile."""

    USE_CACHE = "use_cache"
    REFETCH_MISSING = "refetch_missing"
    REFETCH_EXPIRED = "refetch_expired"
    REFETCH_FORCED = "refetch_forced"

    @property
    def should_fetch(self) -> bool:
        return self is not CacheDecision.USE_CACHE


def decide_cache_action(
    last_fetched_at: datetime | None,
    *,
    now: datetime,
    ttl: timedelta,
    force_refresh: bool = False,
) -> CacheDecision:
    """Decide whether a stored snapshot can be used or GitHub must be called.

    A snapshot is fresh only while ``0 <= now - last_fetched_at < ttl``. The age
    equal to ``ttl`` is already expired. A ``last_fetched_at`` in the future cannot
    be trusted (clock change or bad data), so it is treated as expired. A ``ttl`` of
    zero disables the cache.

    Raises:
        ValueError: if ``ttl`` is negative or either timestamp is timezone-naive.
    """
    if ttl < timedelta(0):
        raise ValueError("ttl must be >= 0.")
    _require_aware(now, "now")

    if force_refresh:
        return CacheDecision.REFETCH_FORCED
    if last_fetched_at is None:
        return CacheDecision.REFETCH_MISSING

    _require_aware(last_fetched_at, "last_fetched_at")
    age = now - last_fetched_at
    if timedelta(0) <= age < ttl:
        return CacheDecision.USE_CACHE
    return CacheDecision.REFETCH_EXPIRED


def is_stale_fallback_eligible(exc: BaseException) -> bool:
    """Whether a failed fresh fetch may fall back to an older stored snapshot.

    Eligible (temporary upstream trouble):
        rate limits (primary and secondary), timeouts, network errors without an
        HTTP status, HTTP 5xx, and an incomplete profile fetch (too many repos failed).

    Not eligible (the stored data could be wrong, or the problem is ours):
        user/resource not found, authentication failures, malformed responses,
        any other 4xx, and every non-GitHub exception.
    """
    # Order matters: the specific classes below all subclass ExternalAPIError.
    if isinstance(exc, APINotFoundError | APIAuthenticationError | InvalidResponseError):
        return False
    if isinstance(exc, APIRateLimitError | APITimeoutError | GitHubProfileIncompleteError):
        return True
    if isinstance(exc, ExternalAPIError):
        if exc.status_code is None:
            return True
        return exc.status_code >= 500
    return False


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
