"""Analysis runs, the skills they demonstrated, and their job matches."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.db_types import JSONType, UTCDateTime, utcnow
from app.services.profile_cache import DataSource

if TYPE_CHECKING:
    from app.models.developer import DeveloperProfile, ProfileSnapshot
    from app.models.job import JobPosting
    from app.models.taxonomy import Skill

RUN_STATUSES = ("running", "completed", "failed")
CACHE_STATUSES = tuple(source.value for source in DataSource)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class AnalysisRun(Base):
    """One analysis of one profile snapshot against the active jobs.

    ``cache_status`` says where the GitHub data came from (fresh fetch, fresh
    cache, or stale cache after a failed fetch); the snapshot's own
    ``fetched_at`` says how old it is. ``created_at`` is always this run's time.

    ``market_fit_score`` is the mean ``match_score`` (0-100) of the top 10
    matched jobs: a job-market fit measure, not a universal readiness score.
    It is NULL when no jobs were available.
    """

    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint(_in_list("status", RUN_STATUSES), name="status"),
        CheckConstraint(
            f"cache_status IS NULL OR {_in_list('cache_status', CACHE_STATUSES)}",
            name="cache_status",
        ),
        CheckConstraint(
            "status <> 'completed' OR ("
            "profile_snapshot_id IS NOT NULL AND cache_status IS NOT NULL "
            "AND completed_at IS NOT NULL AND error_code IS NULL AND error_message IS NULL)",
            name="completed_run_consistency",
        ),
        CheckConstraint(
            "status <> 'failed' OR error_code IS NOT NULL", name="failed_run_has_error"
        ),
        CheckConstraint(
            "market_fit_score IS NULL OR (market_fit_score >= 0 AND market_fit_score <= 100)",
            name="market_fit_score_range",
        ),
        CheckConstraint("jobs_considered >= 0", name="jobs_considered_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    developer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("developer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    # NO ACTION: a snapshot used by a run cannot be removed while the run exists.
    profile_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("profile_snapshots.id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    cache_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    matcher_version: Mapped[str] = mapped_column(String(32), nullable=False)
    market_fit_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    jobs_considered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    top_skill_gaps: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    # Sanitized: no URLs, tokens or response bodies.
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    developer: Mapped[DeveloperProfile] = relationship(back_populates="analysis_runs", lazy="raise")
    profile_snapshot: Mapped[ProfileSnapshot | None] = relationship(lazy="raise")
    skills: Mapped[list[AnalysisRunSkill]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    matches: Mapped[list[JobMatch]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="JobMatch.rank",
        lazy="raise",
    )


# Newest-first history per developer: WHERE developer_id = ? ORDER BY created_at DESC.
Index(
    "ix_analysis_runs_developer_created",
    AnalysisRun.developer_id,
    AnalysisRun.created_at.desc(),
)


class AnalysisRunSkill(Base):
    """A skill demonstrated in one analysis run, with the evidence used then.

    ``evidence`` items reference ``repository_snapshots.id`` values from the run's
    profile snapshot, which are kept as long as the run exists.
    """

    __tablename__ = "analysis_run_skills"
    __table_args__ = (UniqueConstraint("analysis_run_id", "skill_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id"), nullable=False, index=True)
    proficiency_score: Mapped[float] = mapped_column(Float, nullable=False)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)

    analysis_run: Mapped[AnalysisRun] = relationship(back_populates="skills", lazy="raise")
    skill: Mapped[Skill] = relationship(lazy="raise")


class DeveloperSkill(Base):
    """A developer's current skills, rewritten from each completed analysis run."""

    __tablename__ = "developer_skills"
    __table_args__ = (UniqueConstraint("developer_id", "skill_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    developer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("developer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id"), nullable=False, index=True)
    proficiency_score: Mapped[float] = mapped_column(Float, nullable=False)
    evidence_repos: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    sources: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    analysis_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    developer: Mapped[DeveloperProfile] = relationship(back_populates="skills", lazy="raise")
    skill: Mapped[Skill] = relationship(lazy="raise")
    analysis_run: Mapped[AnalysisRun | None] = relationship(lazy="raise")


class JobMatch(Base):
    """One scored job within an analysis run (top N are stored, ranked from 1)."""

    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint("analysis_run_id", "job_id"),
        UniqueConstraint("analysis_run_id", "rank"),
        CheckConstraint("rank >= 1", name="rank_positive"),
        CheckConstraint("match_score >= 0 AND match_score <= 100", name="match_score_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False
    )
    # NO ACTION: jobs are expired, never deleted, so match history stays intact.
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id"), nullable=False, index=True
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    job_title_snapshot: Mapped[str] = mapped_column(String(500), nullable=False)
    job_company_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    # The job's content_hash when it was scored (migration 0005). NULL for rows
    # written before it; the plan's 0007 may make it NOT NULL.
    job_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    match_score: Mapped[float] = mapped_column(Float, nullable=False)
    overlap_score: Mapped[float] = mapped_column(Float, nullable=False)
    jaccard: Mapped[float] = mapped_column(Float, nullable=False)
    recency_bonus: Mapped[float] = mapped_column(Float, nullable=False)
    tfidf_similarity: Mapped[float] = mapped_column(Float, nullable=False)
    matched_skills: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    missing_required_skills: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    missing_preferred_skills: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)

    analysis_run: Mapped[AnalysisRun] = relationship(back_populates="matches", lazy="raise")
    job: Mapped[JobPosting] = relationship(lazy="raise")
