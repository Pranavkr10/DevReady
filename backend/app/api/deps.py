"""Shared FastAPI dependencies for configuration, auth, and services."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from functools import lru_cache, partial

from fastapi import Header, HTTPException, status

from app.clients.job_api_client import ArbeitnowJobClient, JobAPIClient
from app.core.config import settings
from app.core.exceptions import ConfigurationError
from app.services.matchers.tfidf import TfidfMatcher
from app.services.profile_service import ProfileFetch, fetch_github_profile
from app.services.rate_limit import FetchRateLimiter
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy


@lru_cache(maxsize=1)
def get_skill_taxonomy() -> SkillTaxonomy:
    """Load and cache the canonical skill taxonomy singleton."""
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


@lru_cache(maxsize=1)
def get_tfidf_matcher() -> TfidfMatcher:
    """Return a shared TfidfMatcher instance so fitted corpora are reused."""
    return TfidfMatcher()


async def get_job_client() -> AsyncIterator[JobAPIClient]:
    """Yield an ArbeitnowJobClient and close its HTTP pool cleanly."""
    async with ArbeitnowJobClient() as client:
        yield client


def get_profile_fetch() -> ProfileFetch:
    """The GitHub profile fetch used by the profile endpoint (tests override it)."""
    return partial(fetch_github_profile, settings)


@lru_cache(maxsize=1)
def get_fetch_rate_limiter() -> FetchRateLimiter:
    """One limiter per process for GitHub profile fetches."""
    return FetchRateLimiter(
        per_client=settings.PROFILE_FETCH_LIMIT_PER_CLIENT,
        global_limit=settings.PROFILE_FETCH_LIMIT_GLOBAL,
        window_seconds=settings.PROFILE_FETCH_LIMIT_WINDOW_SECONDS,
    )


def get_clock() -> Callable[[], datetime]:
    """Current UTC time (tests override it to control cache ages)."""
    return lambda: datetime.now(UTC)


def verify_sync_api_key(
    x_sync_token: str | None = Header(default=None, alias="X-Sync-Token"),
) -> None:
    """Protect manual job synchronization with a constant-time token check."""
    try:
        expected = settings.require_job_sync_api_key()
    except ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    if not x_sync_token or not hmac.compare_digest(x_sync_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Sync-Token.",
        )
