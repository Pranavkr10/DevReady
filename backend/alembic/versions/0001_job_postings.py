"""Baseline: job_postings exactly as it existed before Phase 5.2.

Revision ID: 0001_job_postings
Revises:
Create Date: 2026-12-05

This matches what Base.metadata.create_all() produced for JobPosting before
Phase 5.2, so an existing database with only that table can be baselined with
'alembic stamp 0001_job_postings'. The new listing index is added in 0002.

Refuses to run against a database that already has DevReady tables but no
Alembic version (e.g. one created with Base.metadata.create_all()). See
docs/database.md, "Existing databases", for how to baseline those.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_job_postings"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every table any DevReady revision creates.
DEVREADY_TABLES = frozenset(
    {
        "job_postings",
        "skills",
        "skill_aliases",
        "job_skills",
        "developer_profiles",
        "profile_snapshots",
        "repositories",
        "repository_snapshots",
        "analysis_runs",
        "analysis_run_skills",
        "developer_skills",
        "job_matches",
    }
)


class ExistingSchemaError(RuntimeError):
    """The target database already contains DevReady tables."""


def _refuse_existing_schema() -> None:
    if op.get_context().as_sql:
        return  # offline --sql rendering: nothing to inspect
    existing = sorted(set(sa.inspect(op.get_bind()).get_table_names()) & DEVREADY_TABLES)
    if existing:
        raise ExistingSchemaError(
            "Refusing to create the DevReady schema: these tables already exist but the "
            f"database has no Alembic version: {', '.join(existing)}. It was probably "
            "created with Base.metadata.create_all(). Follow docs/database.md "
            "('Existing databases'): inspect it, then either recreate it or run "
            "'alembic stamp <revision>' once its schema matches that revision."
        )


def upgrade() -> None:
    _refuse_existing_schema()
    op.create_table(
        "job_postings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("company", sa.String(length=255), nullable=False),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("is_remote", sa.Boolean(), nullable=False),
        sa.Column("employment_types", sa.JSON(), nullable=False),
        sa.Column("description_raw", sa.Text(), nullable=False),
        sa.Column("description_clean", sa.Text(), nullable=False),
        sa.Column("url", sa.String(length=1024), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("required_skills", sa.JSON(), nullable=False),
        sa.Column("preferred_skills", sa.JSON(), nullable=False),
        sa.Column("salary_min", sa.Float(), nullable=True),
        sa.Column("salary_max", sa.Float(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_expired", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_postings")),
        sa.UniqueConstraint("source", "external_id", name="uq_job_postings_source_external_id"),
    )
    op.create_index(op.f("ix_job_postings_content_hash"), "job_postings", ["content_hash"])
    op.create_index(op.f("ix_job_postings_source"), "job_postings", ["source"])
    op.create_index(op.f("ix_job_postings_is_expired"), "job_postings", ["is_expired"])
    op.create_index("ix_job_postings_active_expires", "job_postings", ["is_expired", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_job_postings_active_expires", table_name="job_postings")
    op.drop_index(op.f("ix_job_postings_is_expired"), table_name="job_postings")
    op.drop_index(op.f("ix_job_postings_source"), table_name="job_postings")
    op.drop_index(op.f("ix_job_postings_content_hash"), table_name="job_postings")
    op.drop_table("job_postings")
