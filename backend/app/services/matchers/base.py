"""Shared matching contracts and configuration types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.services.github_analyzer import GitHubProfileAnalysis, RepoEvidence


@dataclass(frozen=True, slots=True)
class MatchTarget:
    """Normalized job target passed into the explainable matching engine."""

    job_id: str
    title: str
    company: str
    url: str
    description_clean: str
    required_skills: tuple[str, ...] = ()
    preferred_skills: tuple[str, ...] = ()
    location: str | None = None
    is_remote: bool = False
    source: str = "arbeitnow"
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class ScoringWeights:
    """Configurable component weights for overall match scoring."""

    overlap: float = 0.65
    recency: float = 0.20
    tfidf: float = 0.15

    def __post_init__(self) -> None:
        for name, value in (
            ("overlap", self.overlap),
            ("recency", self.recency),
            ("tfidf", self.tfidf),
        ):
            if value < 0:
                raise ValueError(f"Weight {name!r} must be >= 0.")
        if (self.overlap + self.recency + self.tfidf) <= 0:
            raise ValueError("Sum of scoring weights must be > 0.")


@dataclass(frozen=True, slots=True)
class JobMatchResult:
    """Explainable match result for a single job posting."""

    job: MatchTarget
    match_score: float
    overlap_score: float
    jaccard: float
    recency_bonus: float
    tfidf_similarity: float
    matched_skills: tuple[str, ...]
    missing_required_skills: tuple[str, ...]
    missing_preferred_skills: tuple[str, ...]
    evidence: dict[str, tuple[RepoEvidence, ...]] = field(default_factory=dict)


@runtime_checkable
class JobMatcher(Protocol):
    """Strategy protocol for ranking normalized jobs against a GitHub profile."""

    def score_jobs(
        self,
        profile: GitHubProfileAnalysis,
        jobs: list[MatchTarget],
    ) -> list[JobMatchResult]:
        """Score and rank jobs for the given profile."""
        ...
