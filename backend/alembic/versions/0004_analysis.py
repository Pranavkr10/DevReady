"""Analysis tables: analysis_runs, analysis_run_skills, developer_skills, job_matches.

Revision ID: 0004_analysis
Revises: 0003_profiles_and_snapshots
Create Date: 2026-12-05

Foreign keys to profile_snapshots, skills and job_postings use NO ACTION (the
default): checked at the end of each statement, so deleting a developer still
cascades cleanly, but evidence a run used and jobs it matched cannot vanish.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_analysis"
down_revision: str | Sequence[str] | None = "0003_profiles_and_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _json() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("developer_id", sa.Uuid(), nullable=False),
        sa.Column("profile_snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cache_status", sa.String(length=16), nullable=True),
        sa.Column("target_role", sa.String(length=120), nullable=True),
        sa.Column("filters", _json(), nullable=False),
        sa.Column("matcher_version", sa.String(length=32), nullable=False),
        sa.Column("market_fit_score", sa.Float(), nullable=True),
        sa.Column("jobs_considered", sa.Integer(), nullable=False),
        sa.Column("top_skill_gaps", _json(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("completed_at", _ts(), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')", name=op.f("ck_analysis_runs_status")
        ),
        sa.CheckConstraint(
            "cache_status IS NULL OR cache_status IN ('fresh_fetch', 'fresh_cache', 'stale_cache')",
            name=op.f("ck_analysis_runs_cache_status"),
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR ("
            "profile_snapshot_id IS NOT NULL AND cache_status IS NOT NULL "
            "AND completed_at IS NOT NULL AND error_code IS NULL AND error_message IS NULL)",
            name=op.f("ck_analysis_runs_completed_run_consistency"),
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR error_code IS NOT NULL",
            name=op.f("ck_analysis_runs_failed_run_has_error"),
        ),
        sa.CheckConstraint(
            "market_fit_score IS NULL OR (market_fit_score >= 0 AND market_fit_score <= 100)",
            name=op.f("ck_analysis_runs_market_fit_score_range"),
        ),
        sa.CheckConstraint(
            "jobs_considered >= 0", name=op.f("ck_analysis_runs_jobs_considered_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["developer_id"],
            ["developer_profiles.id"],
            name=op.f("fk_analysis_runs_developer_id_developer_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_snapshot_id"],
            ["profile_snapshots.id"],
            name=op.f("fk_analysis_runs_profile_snapshot_id_profile_snapshots"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_runs")),
    )
    op.create_index(
        "ix_analysis_runs_developer_created",
        "analysis_runs",
        ["developer_id", sa.text("created_at DESC")],
    )
    op.create_index(
        op.f("ix_analysis_runs_profile_snapshot_id"), "analysis_runs", ["profile_snapshot_id"]
    )

    op.create_table(
        "analysis_run_skills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("proficiency_score", sa.Float(), nullable=False),
        sa.Column("evidence", _json(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_analysis_run_skills_analysis_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skills.id"], name=op.f("fk_analysis_run_skills_skill_id_skills")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_run_skills")),
        sa.UniqueConstraint(
            "analysis_run_id",
            "skill_id",
            name=op.f("uq_analysis_run_skills_analysis_run_id_skill_id"),
        ),
    )
    op.create_index(op.f("ix_analysis_run_skills_skill_id"), "analysis_run_skills", ["skill_id"])

    op.create_table(
        "developer_skills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("developer_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("proficiency_score", sa.Float(), nullable=False),
        sa.Column("evidence_repos", _json(), nullable=False),
        sa.Column("sources", _json(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", _ts(), nullable=False),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_developer_skills_analysis_run_id_analysis_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["developer_id"],
            ["developer_profiles.id"],
            name=op.f("fk_developer_skills_developer_id_developer_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skills.id"], name=op.f("fk_developer_skills_skill_id_skills")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_developer_skills")),
        sa.UniqueConstraint(
            "developer_id", "skill_id", name=op.f("uq_developer_skills_developer_id_skill_id")
        ),
    )
    op.create_index(
        op.f("ix_developer_skills_analysis_run_id"), "developer_skills", ["analysis_run_id"]
    )
    op.create_index(op.f("ix_developer_skills_skill_id"), "developer_skills", ["skill_id"])

    op.create_table(
        "job_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("job_title_snapshot", sa.String(length=500), nullable=False),
        sa.Column("job_company_snapshot", sa.String(length=255), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=False),
        sa.Column("overlap_score", sa.Float(), nullable=False),
        sa.Column("jaccard", sa.Float(), nullable=False),
        sa.Column("recency_bonus", sa.Float(), nullable=False),
        sa.Column("tfidf_similarity", sa.Float(), nullable=False),
        sa.Column("matched_skills", _json(), nullable=False),
        sa.Column("missing_required_skills", _json(), nullable=False),
        sa.Column("missing_preferred_skills", _json(), nullable=False),
        sa.Column("explanation", _json(), nullable=False),
        sa.CheckConstraint("rank >= 1", name=op.f("ck_job_matches_rank_positive")),
        sa.CheckConstraint(
            "match_score >= 0 AND match_score <= 100",
            name=op.f("ck_job_matches_match_score_range"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_job_matches_analysis_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job_postings.id"], name=op.f("fk_job_matches_job_id_job_postings")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_matches")),
        sa.UniqueConstraint(
            "analysis_run_id", "job_id", name=op.f("uq_job_matches_analysis_run_id_job_id")
        ),
        sa.UniqueConstraint(
            "analysis_run_id", "rank", name=op.f("uq_job_matches_analysis_run_id_rank")
        ),
    )
    op.create_index(op.f("ix_job_matches_job_id"), "job_matches", ["job_id"])


def downgrade() -> None:
    op.drop_table("job_matches")
    op.drop_table("developer_skills")
    op.drop_table("analysis_run_skills")
    op.drop_table("analysis_runs")
