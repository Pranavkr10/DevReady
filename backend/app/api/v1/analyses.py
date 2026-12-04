"""Explainable profile-to-job matching endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_skill_taxonomy, get_tfidf_matcher
from app.core.config import settings
from app.core.database import get_db_session
from app.repositories.job_repository import JobRepository
from app.schemas.jobs import (
    EvidenceItemResponse,
    MatchedJobResponse,
    MatchRequest,
    MatchResponse,
)
from app.services.github_analyzer import RepoAnalysisInput, analyze_github_profile
from app.services.matchers.base import MatchTarget, ScoringWeights
from app.services.matchers.scoring import ExplainableMatchEngine
from app.services.matchers.tfidf import TfidfMatcher
from app.services.taxonomy import SkillTaxonomy

router = APIRouter(prefix="/analyses", tags=["analyses"])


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
            else ScoringWeights(
                overlap=settings.MATCH_WEIGHT_OVERLAP,
                recency=settings.MATCH_WEIGHT_RECENCY,
                tfidf=settings.MATCH_WEIGHT_TFIDF,
            )
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    repo_inputs: list[RepoAnalysisInput] = []
    readme_texts: dict[str, str] = {}
    commit_timestamps: dict[str, str | None] = {}

    for repo in payload.repositories:
        repo_inputs.append(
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
        )
        if repo.readme:
            readme_texts[repo.name] = repo.readme
        if repo.latest_commit_at:
            commit_timestamps[repo.name] = repo.latest_commit_at

    now = datetime.now(UTC)
    profile_analysis = analyze_github_profile(
        payload.username,
        repo_inputs,
        taxonomy,
        reference_time=now,
    )

    job_repo = JobRepository(session)
    stored_jobs, _ = await job_repo.list_postings(
        include_expired=False,
        keyword=payload.keyword,
        location=payload.location,
        remote=payload.remote,
        limit=200,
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

    engine = ExplainableMatchEngine(
        taxonomy=taxonomy,
        weights=weights,
        tfidf_matcher=tfidf_matcher,
    )
    ranked = engine.score_jobs(
        profile_analysis,
        targets,
        readme_texts=readme_texts,
        commit_timestamps_by_repo=commit_timestamps,
        reference_time=now,
    )[: payload.limit]

    match_items = [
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

    return MatchResponse(
        username=profile_analysis.username,
        demonstrated_skills=sorted(profile_analysis.demonstrated_skills.keys()),
        total_jobs_evaluated=len(targets),
        matches=match_items,
    )
