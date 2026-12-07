"""Skill taxonomy tables (skills, skill_aliases, job_skills) and the job listing index.

Revision ID: 0002_skills_taxonomy
Revises: 0001_job_postings
Create Date: 2026-12-05

Also adds ix_job_postings_active_last_seen (is_expired, last_seen_at DESC) for
JobRepository's active-job listing. It lives here, not in 0001, so that 0001
stays identical to pre-5.2 create_all() databases that may be stamped at 0001.

Schema only. Skills are synchronized from app/data/skills_taxonomy.json by a
command (Phase 5.3), not seeded here, so taxonomy edits need no migration.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_skills_taxonomy"
down_revision: str | Sequence[str] | None = "0001_job_postings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_index(
        "ix_job_postings_active_last_seen",
        "job_postings",
        ["is_expired", sa.text("last_seen_at DESC")],
    )

    op.create_table(
        "skills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("updated_at", _ts(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skills")),
        sa.UniqueConstraint("slug", name=op.f("uq_skills_slug")),
        sa.UniqueConstraint("name", name=op.f("uq_skills_name")),
    )
    op.create_index(op.f("ix_skills_category"), "skills", ["category"])

    op.create_table(
        "skill_aliases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(length=100), nullable=False),
        sa.Column("normalized_alias", sa.String(length=100), nullable=False),
        sa.Column("is_canonical", sa.Boolean(), nullable=False),
        sa.Column("match_policy", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "match_policy IN ('standard', 'case_sensitive', 'structured_only')",
            name=op.f("ck_skill_aliases_match_policy"),
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"],
            ["skills.id"],
            name=op.f("fk_skill_aliases_skill_id_skills"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skill_aliases")),
        sa.UniqueConstraint("normalized_alias", name=op.f("uq_skill_aliases_normalized_alias")),
    )
    op.create_index(op.f("ix_skill_aliases_skill_id"), "skill_aliases", ["skill_id"])

    op.create_table(
        "job_skills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("requirement_type", sa.String(length=16), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "requirement_type IN ('required', 'preferred')",
            name=op.f("ck_job_skills_requirement_type"),
        ),
        sa.CheckConstraint("weight >= 0", name=op.f("ck_job_skills_weight_non_negative")),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job_postings.id"],
            name=op.f("fk_job_skills_job_id_job_postings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skills.id"], name=op.f("fk_job_skills_skill_id_skills")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_skills")),
        sa.UniqueConstraint("job_id", "skill_id", name=op.f("uq_job_skills_job_id_skill_id")),
    )
    op.create_index(op.f("ix_job_skills_skill_id"), "job_skills", ["skill_id"])


def downgrade() -> None:
    op.drop_table("job_skills")
    op.drop_table("skill_aliases")
    op.drop_table("skills")
    op.drop_index("ix_job_postings_active_last_seen", table_name="job_postings")
