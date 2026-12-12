"""Schemas for POST /api/v1/analyses/github.

Mirrors the frontend's ``AnalysisRequest`` and ``AnalysisResult``
(frontend/src/types/analysis.ts). The analysis runs synchronously and nothing
is saved to ``analysis_runs``; persisted runs and history come later (Phase 5.4.6).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.jobs import MatchResponse
from app.schemas.profiles import CacheStatus

EmploymentType = Literal["full-time", "part-time", "contract", "internship"]


class AnalysisFiltersPayload(BaseModel):
    is_remote: bool | None = None
    location: str | None = Field(default=None, max_length=100)
    # Accepted so the form's request validates; not applied yet (see meta.ignored_filters).
    employment_types: list[EmploymentType] | None = None
    salary_min: int | None = Field(default=None, ge=0)
    published_after: date | None = None


class GitHubAnalysisRequest(BaseModel):
    username: str = Field(min_length=1, max_length=39)
    target_role: str = Field(min_length=1, max_length=120)
    include_issues_and_prs: bool = False
    filters: AnalysisFiltersPayload = Field(default_factory=AnalysisFiltersPayload)


class AnalysisMetaResponse(BaseModel):
    cache_status: CacheStatus
    profile_fetched_at: datetime
    target_role: str = Field(description="Echoed back; it doesn't change the ranking yet.")
    matcher_version: str
    jobs_excluded: int = Field(description="Active jobs removed by the filters before scoring.")
    ignored_filters: list[str] = Field(
        description="Filters that were sent but aren't supported yet, so they had no effect."
    )


class ScoredReadiness(BaseModel):
    status: Literal["scored"] = "scored"
    score: float = Field(ge=0, le=100, description="The best match score among the jobs scored.")


class InsufficientEvidence(BaseModel):
    status: Literal["insufficient_evidence"] = "insufficient_evidence"
    score: None = None
    reason: str
    threshold: str


Readiness = Annotated[ScoredReadiness | InsufficientEvidence, Field(discriminator="status")]


class GitHubAnalysisResponse(BaseModel):
    meta: AnalysisMetaResponse
    readiness: Readiness
    match: MatchResponse
