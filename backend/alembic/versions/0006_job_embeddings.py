"""Job embeddings: one aggregated MiniLM vector per job and embedding version.

Revision ID: 0006_job_embeddings
Revises: 0005_job_normalization_metadata
Create Date: 2026-12-08

Creates job_embeddings (plan section 4.2):

- job_id -> job_postings.id ON DELETE CASCADE (embeddings are derived data);
- embedding_version VARCHAR(128), input_hash VARCHAR(64) (SHA-256 hex);
- dim, window_count, windows_truncated, token_count;
- vector BYTEA: float32 little-endian, CHECK length(vector) = dim * 4;
- unique (job_id, embedding_version); index (embedding_version, updated_at).

A new, empty table: no existing data is touched. Downgrade drops the table;
its vectors can be recomputed with ``python -m app.cli embed-jobs``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_job_embeddings"
down_revision: str | Sequence[str] | None = "0005_job_normalization_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_embeddings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("embedding_version", sa.String(length=128), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("dim", sa.SmallInteger(), nullable=False),
        sa.Column("window_count", sa.SmallInteger(), nullable=False),
        sa.Column("windows_truncated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("dim BETWEEN 1 AND 4096", name=op.f("ck_job_embeddings_dim_range")),
        sa.CheckConstraint(
            "window_count >= 1", name=op.f("ck_job_embeddings_window_count_positive")
        ),
        sa.CheckConstraint(
            "token_count >= 0", name=op.f("ck_job_embeddings_token_count_non_negative")
        ),
        sa.CheckConstraint(
            "length(vector) = dim * 4", name=op.f("ck_job_embeddings_vector_length")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job_postings.id"],
            name=op.f("fk_job_embeddings_job_id_job_postings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_embeddings")),
        sa.UniqueConstraint(
            "job_id",
            "embedding_version",
            name=op.f("uq_job_embeddings_job_id_embedding_version"),
        ),
    )
    op.create_index(
        "ix_job_embeddings_version_updated",
        "job_embeddings",
        ["embedding_version", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_job_embeddings_version_updated", table_name="job_embeddings")
    op.drop_table("job_embeddings")
