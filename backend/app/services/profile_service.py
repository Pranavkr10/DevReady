"""Profile retrieval: cache rules, GitHub fetch, persistence and stale fallback.

Orchestrates the existing pieces and adds no GitHub logic of its own:

- ``profile_cache.decide_cache_action`` decides between the stored snapshot and
  a fresh fetch, and ``is_stale_fallback_eligible`` decides whether a failed
  fetch may fall back to it.
- The fetch itself is ``GitHubProfileFetcher`` over ``GitHubClient`` (see
  ``fetch_github_profile``); tests inject a fake.
- ``ProfileRepository`` stores each successful fetch as a new snapshot.
- ``analyze_github_profile`` builds the per-repository evidence for the response.

The read transaction is closed before GitHub is called, so no database
connection is held during a fetch that can take tens of seconds.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.repositories.profile_repository import ProfileRepository
from app.schemas.profiles import (
    CacheStatus,
    GitHubUserSummaryResponse,
    ProfileOverviewResponse,
    ProfileRepoResponse,
    RepoAnalysisResponse,
)
from app.services.github_analyzer import analyze_github_profile
from app.services.github_profile_fetcher import FetchedProfile, GitHubProfileFetcher
from app.services.profile_cache import DataSource, decide_cache_action, is_stale_fallback_eligible
from app.services.rate_limit import ProfileFetchRateLimited
from app.services.taxonomy import SkillTaxonomy

logger = logging.getLogger(__name__)

ProfileFetch = Callable[[str, bool], Awaitable[FetchedProfile]]
"""``(username, include_issues) -> FetchedProfile``; raises the fetcher's errors."""

SAVE_ATTEMPTS = 2

_CACHE_STATUS: dict[DataSource, CacheStatus] = {
    DataSource.FRESH_FETCH: "fresh",
    DataSource.FRESH_CACHE: "cached",
    DataSource.STALE_CACHE: "stale",
}


@dataclass(frozen=True, slots=True)
class ProfileResult:
    profile: FetchedProfile
    source: DataSource

    @property
    def cache_status(self) -> CacheStatus:
        return _CACHE_STATUS[self.source]


async def fetch_github_profile(
    settings: Settings, username: str, include_issues: bool
) -> FetchedProfile:
    """Fetch a profile from GitHub with the configured limits.

    Raises ``ConfigurationError`` when ``GITHUB_TOKEN`` is missing, and the
    fetcher's errors otherwise (see ``GitHubProfileFetcher.fetch``).
    """
    token = settings.require_github_token()
    async with GitHubClient(token) as client:
        fetcher = GitHubProfileFetcher.from_settings(
            client, settings, include_issues=include_issues
        )
        return await fetcher.fetch(username)


class ProfileService:
    """Serve one GitHub profile from the cache or a fresh fetch."""

    def __init__(
        self,
        session: AsyncSession,
        fetch: ProfileFetch,
        *,
        ttl: timedelta,
        clock: Callable[[], datetime] | None = None,
        fetch_guard: Callable[[], None] | None = None,
    ) -> None:
        """``fetch_guard`` runs right before each GitHub fetch and may raise
        ``ProfileFetchRateLimited``; cache hits never call it."""
        self._session = session
        self._fetch = fetch
        self._fetch_guard = fetch_guard
        self._ttl = ttl
        self._clock = clock or (lambda: datetime.now(UTC))
        self._repository = ProfileRepository(session)

    async def get_profile(
        self, username: str, *, refresh: bool = False, include_issues: bool = False
    ) -> ProfileResult:
        """Return the profile and where it came from.

        Raises the fetch error unchanged when there is no usable fallback: no
        stored snapshot, or an error that must not fall back (user not found,
        authentication, malformed response, other 4xx). Raises
        ``ProfileFetchRateLimited`` when the fetch limit is reached and there is
        no snapshot to serve instead.
        """
        stored = await self._repository.get_latest_snapshot(username, require_issues=include_issues)
        await self._end_transaction()

        decision = decide_cache_action(
            stored.profile.fetched_at if stored else None,
            now=self._clock(),
            ttl=self._ttl,
            force_refresh=refresh,
        )
        if stored is not None and not decision.should_fetch:
            return ProfileResult(stored.profile, DataSource.FRESH_CACHE)

        try:
            if self._fetch_guard is not None:
                self._fetch_guard()
            fetched = await self._fetch(username, include_issues)
        except Exception as exc:
            # Our own fetch limit falls back like GitHub's rate limit does.
            fallback_ok = isinstance(exc, ProfileFetchRateLimited) or is_stale_fallback_eligible(
                exc
            )
            if stored is not None and fallback_ok:
                logger.warning(
                    "GitHub fetch failed (%s, status=%s); serving stored snapshot %s.",
                    type(exc).__name__,
                    getattr(exc, "status_code", None),
                    stored.snapshot_id,
                )
                return ProfileResult(stored.profile, DataSource.STALE_CACHE)
            raise

        await self._save(fetched)
        return ProfileResult(fetched, DataSource.FRESH_FETCH)

    async def _save(self, profile: FetchedProfile) -> None:
        """Insert the snapshot; retry once if a concurrent request created rows first.

        Two first requests for one user both find no developer and both insert
        one. The unique ``github_id`` (or a repository's unique key) rejects the
        second flush; its transaction is rolled back and the retry finds the
        committed rows and adds its own snapshot.
        """
        for attempt in range(1, SAVE_ATTEMPTS + 1):
            await self._end_transaction()
            try:
                async with self._session.begin():
                    await self._repository.save_snapshot(profile)
                return
            except IntegrityError:
                if attempt == SAVE_ATTEMPTS:
                    raise
                logger.info("Concurrent profile save for %s; retrying.", profile.username.lower())

    async def _end_transaction(self) -> None:
        if self._session.in_transaction():
            await self._session.commit()


def to_overview_response(
    result: ProfileResult, taxonomy: SkillTaxonomy, *, now: datetime
) -> ProfileOverviewResponse:
    """Serialize a profile with its per-repository analysis at ``now``."""
    profile = result.profile
    analysis = analyze_github_profile(
        profile.username, profile.to_analysis_inputs(), taxonomy, reference_time=now
    )
    summaries = {summary.name: summary for summary in analysis.repos}
    user = profile.user

    repos = []
    for repo in profile.repos:
        summary = summaries[repo.name]
        repos.append(
            ProfileRepoResponse(
                name=repo.name,
                html_url=repo.html_url,
                description=repo.description,
                language=repo.primary_language,
                topics=list(repo.topics),
                stargazers_count=repo.stars,
                forks_count=repo.forks,
                pushed_at=repo.pushed_at,
                analysis=RepoAnalysisResponse(
                    days_since_push=summary.days_since_push,
                    activity_status=summary.activity_status,
                    activity_weight=summary.activity_weight,
                    languages=summary.languages,
                    detected_skills=list(summary.detected_skills),
                    open_issue_count=summary.open_issue_count,
                ),
            )
        )

    return ProfileOverviewResponse(
        user=GitHubUserSummaryResponse(
            login=user.login,
            name=user.name,
            avatar_url=user.avatar_url,
            html_url=user.html_url,
            bio=user.bio,
            company=user.company,
            location=user.location,
            public_repos=user.public_repos,
            followers=user.followers,
            following=user.following,
            created_at=user.created_at,
        ),
        fetched_at=profile.fetched_at,
        cache_status=result.cache_status,
        include_issues=profile.include_issues,
        is_partial=profile.is_partial,
        attempted_repo_count=profile.attempted_repo_count,
        language_distribution=analysis.language_distribution,
        commit_recency_days=analysis.commit_recency_days,
        repos=repos,
    )
