"""Response schemas for GET /api/v1/profiles/{username}.

Mirrors the frontend's proposed ``ProfileOverview`` (frontend/src/types/profile.ts)
with one deliberate difference: repositories carry no ``size``, ``is_fork`` or
``is_archived``. ``GitHubClient.get_repositories`` already drops forks, archived
and empty repositories, and neither ``FetchedRepository`` nor
``repository_snapshots`` stores those fields, so a cached response could not
supply them. Every repository returned was analyzed, so ``analysis`` is always set.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

CacheStatus = Literal["fresh", "cached", "stale"]
ActivityStatus = Literal["active", "dormant", "unknown"]


class GitHubUserSummaryResponse(BaseModel):
    login: str
    name: str | None
    avatar_url: str | None
    html_url: str
    bio: str | None
    company: str | None
    location: str | None
    public_repos: int
    followers: int
    following: int
    created_at: datetime | None


class RepoAnalysisResponse(BaseModel):
    days_since_push: int | None
    activity_status: ActivityStatus
    activity_weight: float
    languages: dict[str, int] = Field(description="Language bytes after sanitising.")
    detected_skills: list[str]
    open_issue_count: int


class ProfileRepoResponse(BaseModel):
    name: str
    html_url: str
    description: str | None
    language: str | None
    topics: list[str]
    stargazers_count: int
    forks_count: int
    pushed_at: datetime | None
    analysis: RepoAnalysisResponse


class ProfileOverviewResponse(BaseModel):
    user: GitHubUserSummaryResponse
    fetched_at: datetime = Field(description="When the GitHub data was fetched.")
    cache_status: CacheStatus = Field(
        description=(
            "fresh: fetched during this request; cached: stored snapshot within "
            "PROFILE_CACHE_TTL_MINUTES; stale: an older snapshot served because a "
            "fresh fetch failed with a temporary GitHub error."
        )
    )
    include_issues: bool = Field(description="Whether open issues were fetched.")
    is_partial: bool = Field(description="Some repositories could not be fully fetched.")
    attempted_repo_count: int
    language_distribution: dict[str, int]
    commit_recency_days: int | None = Field(
        description="Days since the most recent push (not an exact commit time)."
    )
    repos: list[ProfileRepoResponse]


class ErrorResponse(BaseModel):
    """Body of every error this endpoint returns."""

    detail: str
    code: str
