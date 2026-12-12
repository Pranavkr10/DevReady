"""Score a developer's repositories against stored job postings.

Shared by ``POST /analyses/match`` (repositories sent by the caller) and
``POST /analyses/github`` (repositories fetched from GitHub). Reads stored
postings only: it never calls GitHub or a job board.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.repositories.job_repository import JobRepository
from app.schemas.jobs import EvidenceItemResponse, MatchedJobResponse, MatchResponse
from app.services.github_analyzer import (
    GitHubProfileAnalysis,
    RepoAnalysisInput,
    analyze_github_profile,
)
from app.services.matchers.base import MatchTarget, ScoringWeights
from app.services.matchers.scoring import ExplainableMatchEngine
from app.services.matchers.tfidf import TfidfMatcher
from app.services.taxonomy import SkillTaxonomy

# The most recently seen active postings that are scored per request.
MAX_JOBS_SCORED = 200


def default_weights() -> ScoringWeights:
    return ScoringWeights(
        overlap=settings.MATCH_WEIGHT_OVERLAP,
        recency=settings.MATCH_WEIGHT_RECENCY,
        tfidf=settings.MATCH_WEIGHT_TFIDF,
    )


@dataclass(frozen=True)
class JobMatchResult:
    response: MatchResponse
    analysis: GitHubProfileAnalysis
    jobs_matching_filters: int
    """Active postings that pass the filters (up to ``MAX_JOBS_SCORED`` are scored)."""


async def match_jobs(
    session: AsyncSession,
    *,
    taxonomy: SkillTaxonomy,
    tfidf_matcher: TfidfMatcher,
    username: str,
    repositories: Sequence[RepoAnalysisInput],
    commit_timestamps: Mapping[str, str | None],
    weights: ScoringWeights,
    now: datetime,
    keyword: str | None = None,
    location: str | None = None,
    remote: bool | None = None,
    limit: int = 20,
) -> JobMatchResult:
    """Analyze ``repositories`` and rank the matching active postings."""
    analysis = analyze_github_profile(username, repositories, taxonomy, reference_time=now)
    readme_texts = {repo.name: repo.readme for repo in repositories if repo.readme}

    stored_jobs, matching = await JobRepository(session).list_postings(
        include_expired=False,
        keyword=keyword,
        location=location,
        remote=remote,
        limit=MAX_JOBS_SCORED,
        offset=0,
    )
    targets = [
        MatchTarget(
            job_id=str(row.id),
            title=row.title,
            company=row.company,
            url=row.url,
            description_clean=row.description_clean,
            required_skills=tuple(row.required_skills or ()),
            preferred_skills=tuple(row.preferred_skills or ()),
            location=row.location,
            is_remote=row.is_remote,
            source=row.source,
            source_url=row.source_url,
        )
        for row in stored_jobs
    ]

    engine = ExplainableMatchEngine(taxonomy=taxonomy, weights=weights, tfidf_matcher=tfidf_matcher)
    ranked = engine.score_jobs(
        analysis,
        targets,
        readme_texts=readme_texts,
        commit_timestamps_by_repo=dict(commit_timestamps),
        reference_time=now,
    )[:limit]

    matches = [
        MatchedJobResponse(
            job_id=res.job.job_id,
            title=res.job.title,
            company=res.job.company,
            location=res.job.location,
            is_remote=res.job.is_remote,
            url=res.job.url,
            source=res.job.source,
            source_url=res.job.source_url,
            match_score=res.match_score,
            overlap_score=res.overlap_score,
            jaccard=res.jaccard,
            recency_bonus=res.recency_bonus,
            tfidf_similarity=res.tfidf_similarity,
            matched_skills=list(res.matched_skills),
            missing_required_skills=list(res.missing_required_skills),
            missing_preferred_skills=list(res.missing_preferred_skills),
            evidence={
                skill: [
                    EvidenceItemResponse(
                        repo_name=ev.repo_name,
                        source=ev.source,
                        filename=ev.filename,
                        pushed_at=ev.pushed_at,
                        days_since_push=ev.days_since_push,
                        activity_status=ev.activity_status,
                        activity_weight=ev.activity_weight,
                    )
                    for ev in ev_list
                ]
                for skill, ev_list in res.evidence.items()
            },
        )
        for res in ranked
    ]

    return JobMatchResult(
        response=MatchResponse(
            username=analysis.username,
            demonstrated_skills=sorted(analysis.demonstrated_skills.keys()),
            total_jobs_evaluated=len(targets),
            matches=matches,
        ),
        analysis=analysis,
        jobs_matching_filters=matching,
    )


async def count_active_jobs(session: AsyncSession) -> int:
    _, total = await JobRepository(session).list_postings(include_expired=False, limit=1)
    return total
