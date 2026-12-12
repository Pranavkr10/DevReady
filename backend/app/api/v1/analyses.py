"""Explainable profile-to-job matching endpoints."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_clock,
    get_fetch_rate_limiter,
    get_profile_fetch,
    get_skill_taxonomy,
    get_tfidf_matcher,
)
from app.api.errors import database_error
from app.api.v1.profiles import PROFILE_ERRORS, load_profile
from app.core.database import get_db_session
from app.schemas.analyses import (
    AnalysisMetaResponse,
    GitHubAnalysisRequest,
    GitHubAnalysisResponse,
    InsufficientEvidence,
    ScoredReadiness,
)
from app.schemas.jobs import MatchRequest, MatchResponse
from app.services.github_analyzer import RepoAnalysisInput
from app.services.job_matching import (
    count_active_jobs,
    default_weights,
    match_jobs,
)
from app.services.matchers.base import ScoringWeights
from app.services.matchers.tfidf import TfidfMatcher
from app.services.profile_service import ProfileFetch
from app.services.rate_limit import FetchRateLimiter
from app.services.taxonomy import SkillTaxonomy

router = APIRouter(prefix="/analyses", tags=["analyses"])

# Identifies the ranking a result came from; bump it when scoring changes.
MATCHER_VERSION = "explainable-tfidf-1"
GITHUB_ANALYSIS_MATCH_LIMIT = 20


@router.post("/match", response_model=MatchResponse)
async def match_profile_against_jobs(
    payload: MatchRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    taxonomy: Annotated[SkillTaxonomy, Depends(get_skill_taxonomy)],
    tfidf_matcher: Annotated[TfidfMatcher, Depends(get_tfidf_matcher)],
) -> MatchResponse:
    """Score pre-fetched GitHub repository data against stored active job postings.

    Never invokes external GitHub or Arbeitnow APIs during matching.
    """
    try:
        weights = (
            ScoringWeights(
                overlap=payload.weights.overlap,
                recency=payload.weights.recency,
                tfidf=payload.weights.tfidf,
            )
            if payload.weights is not None
            else default_weights()
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    repo_inputs = [
        RepoAnalysisInput(
            name=repo.name,
            pushed_at=repo.pushed_at,
            primary_language=repo.primary_language,
            languages=repo.languages,
            readme=repo.readme,
            requirements_txt=repo.requirements_txt,
            package_json=repo.package_json,
            issues=repo.issues,
        )
        for repo in payload.repositories
    ]
    commit_timestamps = {
        repo.name: repo.latest_commit_at for repo in payload.repositories if repo.latest_commit_at
    }

    result = await match_jobs(
        session,
        taxonomy=taxonomy,
        tfidf_matcher=tfidf_matcher,
        username=payload.username,
        repositories=repo_inputs,
        commit_timestamps=commit_timestamps,
        weights=weights,
        now=datetime.now(UTC),
        keyword=payload.keyword,
        location=payload.location,
        remote=payload.remote,
        limit=payload.limit,
    )
    return result.response


@router.post("/github", response_model=GitHubAnalysisResponse, responses=PROFILE_ERRORS)
async def analyze_github_username(
    payload: GitHubAnalysisRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    taxonomy: Annotated[SkillTaxonomy, Depends(get_skill_taxonomy)],
    tfidf_matcher: Annotated[TfidfMatcher, Depends(get_tfidf_matcher)],
    fetch: Annotated[ProfileFetch, Depends(get_profile_fetch)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    limiter: Annotated[FetchRateLimiter, Depends(get_fetch_rate_limiter)],
) -> GitHubAnalysisResponse:
    """Analyze a GitHub username and rank stored jobs against it, in one request.

    The profile comes from ``GET /profiles/{username}``'s cache and fetch rules
    (cache TTL, fetch limit, stale fallback, sanitized errors). Matching uses
    the same engine as ``/analyses/match``. Nothing is stored in
    ``analysis_runs``.

    Applied filters: ``is_remote`` and ``location``. ``employment_types``,
    ``salary_min`` and ``published_after`` are accepted but not applied yet;
    they're listed in ``meta.ignored_filters``. ``target_role`` is echoed back
    and doesn't change the ranking. ``readiness.score`` is the best match score
    among the jobs scored.
    """
    profile_result = await load_profile(
        payload.username,
        request=request,
        session=session,
        fetch=fetch,
        clock=clock,
        limiter=limiter,
        include_issues=payload.include_issues_and_prs,
    )
    profile = profile_result.profile
    filters = payload.filters
    location = filters.location.strip() if filters.location else None

    try:
        result = await match_jobs(
            session,
            taxonomy=taxonomy,
            tfidf_matcher=tfidf_matcher,
            username=profile.username,
            repositories=profile.to_analysis_inputs(),
            commit_timestamps=profile.commit_timestamps(),
            weights=default_weights(),
            now=clock(),
            location=location or None,
            remote=filters.is_remote,
            limit=GITHUB_ANALYSIS_MATCH_LIMIT,
        )
        active_jobs = await count_active_jobs(session)
    except Exception as exc:
        mapped = database_error(exc)
        if mapped is None:
            raise
        raise mapped from exc

    match = result.response
    ignored = [
        name
        for name, value in (
            ("employment_types", filters.employment_types),
            ("salary_min", filters.salary_min),
            ("published_after", filters.published_after),
        )
        if value
    ]

    return GitHubAnalysisResponse(
        meta=AnalysisMetaResponse(
            cache_status=profile_result.cache_status,
            profile_fetched_at=profile.fetched_at,
            target_role=payload.target_role,
            matcher_version=MATCHER_VERSION,
            jobs_excluded=max(active_jobs - result.jobs_matching_filters, 0),
            ignored_filters=ignored,
        ),
        readiness=_readiness(
            repo_count=len(profile.repos),
            skill_count=len(match.demonstrated_skills),
            jobs_scored=match.total_jobs_evaluated,
            best_score=max((m.match_score for m in match.matches), default=None),
        ),
        match=match,
    )


def _readiness(
    *, repo_count: int, skill_count: int, jobs_scored: int, best_score: float | None
) -> ScoredReadiness | InsufficientEvidence:
    """Scored only when there is something on both sides to compare."""
    threshold = "At least one repository with a detectable skill, and one matching job."
    if skill_count == 0:
        repos = f"{repo_count} {'repository' if repo_count == 1 else 'repositories'}"
        return InsufficientEvidence(
            reason=f"{repos} analyzed, no detectable skills.", threshold=threshold
        )
    if jobs_scored == 0 or best_score is None:
        return InsufficientEvidence(
            reason="No stored jobs match these filters.", threshold=threshold
        )
    return ScoredReadiness(score=round(min(max(best_score, 0.0), 100.0), 1))
