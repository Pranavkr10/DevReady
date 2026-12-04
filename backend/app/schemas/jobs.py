"""Pydantic v2 request and response schemas for jobs and matching."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class JobPostingResponse(BaseModel):
    """Serialized job posting stored in the database."""

    id: uuid.UUID
    external_id: str
    source: str
    title: str
    company: str
    location: str | None
    is_remote: bool
    employment_types: list[str]
    description_clean: str
    url: str
    source_url: str | None
    tags: list[str]
    required_skills: list[str]
    preferred_skills: list[str]
    salary_min: float | None
    salary_max: float | None
    published_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    is_expired: bool


class JobListResponse(BaseModel):
    """Paginated list of stored job postings."""

    items: list[JobPostingResponse]
    total: int
    limit: int
    offset: int


class JobSyncRequest(BaseModel):
    """Optional parameters for a protected job sync trigger."""

    max_pages: int = Field(default=3, ge=1, le=20)
    start_page: int = Field(default=1, ge=1)
    keyword: str | None = None
    location: str | None = None
    remote: bool | None = None


class JobSyncResponse(BaseModel):
    """Result summary of a job synchronization run."""

    source: str
    pages_fetched: int
    fetched_count: int
    inserted_count: int
    updated_count: int
    expired_count: int
    duplicate_count: int = Field(
        default=0,
        description="Postings merged into an existing row by content hash (re-posts).",
    )
    partial_failure: bool
    errors: list[str]


class RepoInputPayload(BaseModel):
    """Pre-fetched GitHub repository data submitted for matching."""

    name: str = Field(min_length=1)
    pushed_at: str | None = None
    primary_language: str | None = None
    languages: dict[str, int] = Field(default_factory=dict)
    readme: str | None = None
    requirements_txt: str | None = None
    package_json: str | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)
    latest_commit_at: str | None = None


class MatchWeightsPayload(BaseModel):
    """Optional custom scoring weights."""

    overlap: float = Field(default=0.65, ge=0.0)
    recency: float = Field(default=0.20, ge=0.0)
    tfidf: float = Field(default=0.15, ge=0.0)


class MatchRequest(BaseModel):
    """Request payload for explainable job matching against stored postings."""

    username: str = Field(min_length=1)
    repositories: list[RepoInputPayload] = Field(default_factory=list)
    keyword: str | None = None
    location: str | None = None
    remote: bool | None = None
    limit: int = Field(default=20, ge=1, le=100)
    weights: MatchWeightsPayload | None = None


class EvidenceItemResponse(BaseModel):
    """Traceable repository evidence backing a matched skill."""

    repo_name: str
    source: str
    filename: str | None
    pushed_at: str | None
    days_since_push: int | None
    activity_status: str
    activity_weight: float


class MatchedJobResponse(BaseModel):
    """Single ranked job match with explainable component breakdown."""

    job_id: str
    title: str
    company: str
    location: str | None
    is_remote: bool
    url: str
    source: str
    source_url: str | None
    match_score: float
    overlap_score: float = Field(description="Weighted coverage of the job's skills (required x1.0, preferred x0.5).")
    jaccard: float = Field(description="Jaccard similarity of skill sets, shown for transparency only.")
    recency_bonus: float
    tfidf_similarity: float
    matched_skills: list[str]
    missing_required_skills: list[str]
    missing_preferred_skills: list[str]
    evidence: dict[str, list[EvidenceItemResponse]]


class MatchResponse(BaseModel):
    """Ranked list of explainable job matches for a developer profile."""

    username: str
    demonstrated_skills: list[str]
    total_jobs_evaluated: int
    matches: list[MatchedJobResponse]
