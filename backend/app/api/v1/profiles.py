"""Profile analysis and retrieval endpoints."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_clock, get_fetch_rate_limiter, get_profile_fetch, get_skill_taxonomy
from app.api.errors import APIError, database_error, github_profile_error
from app.core.config import settings
from app.core.database import get_db_session
from app.schemas.profiles import ErrorResponse, ProfileOverviewResponse
from app.services.profile_service import (
    ProfileFetch,
    ProfileResult,
    ProfileService,
    to_overview_response,
)
from app.services.rate_limit import FetchRateLimiter
from app.services.taxonomy import SkillTaxonomy

router = APIRouter(prefix="/profiles", tags=["profiles"])

# GitHub logins: letters, digits and hyphens, 1-39 characters, not starting with
# a hyphen. Some older accounts end with or repeat hyphens, so those are allowed.
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")

PROFILE_ERRORS = {
    code: {"model": ErrorResponse, "description": description}
    for code, description in {
        404: "github_user_not_found",
        422: "invalid_username",
        429: (
            "profile_fetch_rate_limited (this server's fetch limit) or github_rate_limited; "
            "Retry-After when known"
        ),
        502: "github_profile_incomplete or github_upstream_error",
        500: "database_error",
        503: "github_unavailable (token missing or rejected) or database_unavailable",
        504: "github_timeout",
    }.items()
}


@router.get("/{username}", response_model=ProfileOverviewResponse, responses=PROFILE_ERRORS)
async def get_profile(
    username: str,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    taxonomy: Annotated[SkillTaxonomy, Depends(get_skill_taxonomy)],
    fetch: Annotated[ProfileFetch, Depends(get_profile_fetch)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    limiter: Annotated[FetchRateLimiter, Depends(get_fetch_rate_limiter)],
    refresh: Annotated[bool, Query(description="Ignore the cache and fetch again.")] = False,
    include_issues: Annotated[bool, Query(description="Also fetch open issues.")] = False,
) -> ProfileOverviewResponse:
    """A GitHub profile with per-repository evidence.

    Served from the stored snapshot while it is younger than
    ``PROFILE_CACHE_TTL_MINUTES`` (``cache_status: "cached"``), otherwise fetched
    from GitHub and stored (``"fresh"``). If that fetch fails with a temporary
    error (rate limit, timeout, 5xx, network, incomplete profile) and a snapshot
    exists, the snapshot is served with ``"stale"``. A snapshot fetched without
    issues never serves ``include_issues=true``.

    GitHub fetches (not cache hits) are limited per client and globally (the
    ``PROFILE_FETCH_LIMIT_*`` settings). Over the limit, a stored snapshot is
    served as ``"stale"``; without one the response is 429.
    """
    result = await load_profile(
        username,
        request=request,
        session=session,
        fetch=fetch,
        clock=clock,
        limiter=limiter,
        refresh=refresh,
        include_issues=include_issues,
    )
    return to_overview_response(result, taxonomy, now=clock())


async def load_profile(
    username: str,
    *,
    request: Request,
    session: AsyncSession,
    fetch: ProfileFetch,
    clock: Callable[[], datetime],
    limiter: FetchRateLimiter,
    refresh: bool = False,
    include_issues: bool = False,
) -> ProfileResult:
    """Validate ``username`` and load its profile (cache, fetch limit, fallback).

    Errors become sanitized ``APIError`` responses (see ``PROFILE_ERRORS``).
    """
    if not USERNAME_RE.fullmatch(username):
        raise APIError(422, "invalid_username", "That isn't a valid GitHub username.")

    service = ProfileService(
        session,
        fetch,
        ttl=timedelta(minutes=settings.PROFILE_CACHE_TTL_MINUTES),
        clock=clock,
        fetch_guard=partial(limiter.acquire, _client_key(request)),
    )
    try:
        return await service.get_profile(username, refresh=refresh, include_issues=include_issues)
    except Exception as exc:
        mapped = github_profile_error(exc, username=username) or database_error(exc)
        if mapped is None:
            raise
        raise mapped from exc


def _client_key(request: Request) -> str:
    """The client address uvicorn resolved (Render forwards the real client IP)."""
    return request.client.host if request.client else "unknown"
