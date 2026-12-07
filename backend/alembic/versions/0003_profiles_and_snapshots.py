"""Developer identity and point-in-time GitHub snapshots.

Revision ID: 0003_profiles_and_snapshots
Revises: 0002_skills_taxonomy
Create Date: 2026-12-05

developer_profiles, profile_snapshots, repositories, repository_snapshots.
(developer_skills references analysis_runs, so it is created in 0004.)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_profiles_and_snapshots"
down_revision: str | Sequence[str] | None = "0002_skills_taxonomy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def _json() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "developer_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("github_id", sa.BigInteger(), nullable=False),
        sa.Column("github_username", sa.String(length=39), nullable=True),
        sa.Column("display_login", sa.String(length=39), nullable=False),
        sa.Column("avatar_url", sa.String(length=512), nullable=True),
        sa.Column("bio", sa.Text(), nullable=True),
        sa.Column("public_repos_count", sa.Integer(), nullable=False),
        sa.Column("last_fetched_at", _ts(), nullable=True),
        sa.Column("created_at", _ts(), nullable=False),
        sa.Column("updated_at", _ts(), nullable=False),
        sa.CheckConstraint(
            "github_username IS NULL OR github_username = lower(github_username)",
            name=op.f("ck_developer_profiles_github_username_lowercase"),
        ),
        sa.CheckConstraint(
            "public_repos_count >= 0",
            name=op.f("ck_developer_profiles_public_repos_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_developer_profiles")),
        sa.UniqueConstraint("github_id", name=op.f("uq_developer_profiles_github_id")),
        sa.UniqueConstraint("github_username", name=op.f("uq_developer_profiles_github_username")),
    )

    op.create_table(
        "profile_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("developer_id", sa.Uuid(), nullable=False),
        sa.Column("fetched_at", _ts(), nullable=False),
        sa.Column("schema_version", sa.SmallInteger(), nullable=False),
        sa.Column("is_partial", sa.Boolean(), nullable=False),
        sa.Column("attempted_repo_count", sa.Integer(), nullable=False),
        sa.Column("include_issues", sa.Boolean(), nullable=False),
        sa.Column("fetch_failures", _json(), nullable=False),
        sa.Column("user_payload", _json(), nullable=False),
        sa.Column("created_at", _ts(), nullable=False),
        sa.CheckConstraint(
            "attempted_repo_count >= 0",
            name=op.f("ck_profile_snapshots_attempted_repo_count_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["developer_id"],
            ["developer_profiles.id"],
            name=op.f("fk_profile_snapshots_developer_id_developer_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_snapshots")),
    )
    op.create_index(
        "ix_profile_snapshots_developer_fetched",
        "profile_snapshots",
        ["developer_id", sa.text("fetched_at DESC")],
    )

    op.create_table(
        "repositories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("developer_id", sa.Uuid(), nullable=False),
        sa.Column("github_repo_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column("html_url", sa.String(length=512), nullable=True),
        sa.Column("is_fork", sa.Boolean(), nullable=False),
        sa.Column("first_seen_at", _ts(), nullable=False),
        sa.Column("last_seen_at", _ts(), nullable=False),
        sa.ForeignKeyConstraint(
            ["developer_id"],
            ["developer_profiles.id"],
            name=op.f("fk_repositories_developer_id_developer_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repositories")),
        sa.UniqueConstraint(
            "developer_id",
            "github_repo_id",
            name=op.f("uq_repositories_developer_id_github_repo_id"),
        ),
    )

    op.create_table(
        "repository_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profile_snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column("html_url", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("primary_language", sa.String(length=64), nullable=True),
        sa.Column("languages_bytes", _json(), nullable=False),
        sa.Column("detected_manifests", _json(), nullable=False),
        sa.Column("topics", _json(), nullable=False),
        sa.Column("stars_count", sa.Integer(), nullable=False),
        sa.Column("forks_count", sa.Integer(), nullable=False),
        sa.Column("default_branch", sa.String(length=255), nullable=False),
        sa.Column("readme_excerpt", sa.Text(), nullable=True),
        sa.Column("readme_truncated", sa.Boolean(), nullable=False),
        sa.Column("open_issues", _json(), nullable=True),
        sa.Column("pushed_at", _ts(), nullable=True),
        sa.Column("latest_commit_at", _ts(), nullable=True),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_repository_snapshots_position_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["profile_snapshot_id"],
            ["profile_snapshots.id"],
            name=op.f("fk_repository_snapshots_profile_snapshot_id_profile_snapshots"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repositories.id"],
            name=op.f("fk_repository_snapshots_repository_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repository_snapshots")),
        sa.UniqueConstraint(
            "profile_snapshot_id",
            "repository_id",
            name=op.f("uq_repository_snapshots_profile_snapshot_id_repository_id"),
        ),
        sa.UniqueConstraint(
            "profile_snapshot_id",
            "position",
            name=op.f("uq_repository_snapshots_profile_snapshot_id_position"),
        ),
    )
    op.create_index(
        op.f("ix_repository_snapshots_repository_id"), "repository_snapshots", ["repository_id"]
    )


def downgrade() -> None:
    op.drop_table("repository_snapshots")
    op.drop_table("repositories")
    op.drop_table("profile_snapshots")
    op.drop_table("developer_profiles")
