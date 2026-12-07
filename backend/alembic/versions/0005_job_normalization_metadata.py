"""Job normalization metadata: version columns and the provider's raw remote flag.

Revision ID: 0005_job_normalization_metadata
Revises: 0004_analysis
Create Date: 2026-12-06

Adds to job_postings:

- normalization_version SMALLINT NOT NULL DEFAULT 0: 0 means the row was
  written before versioning and is stale;
- taxonomy_version VARCHAR(16) NULL: first 16 hex characters of the SHA-256 of
  the taxonomy used; NULL means unknown (stale);
- normalized_at TIMESTAMPTZ NULL: when the normalized fields were last written;
- provider_remote BOOLEAN NULL: the provider's raw ``remote`` value; NULL until
  the job is next fetched.

Adds to job_matches:

- job_content_hash VARCHAR(64) NULL: the job's ``content_hash`` when it was
  scored. NULL for rows written before this revision (none are written yet).
  The approved plan placed this column in 0007 as NOT NULL; 0007 can tighten
  it once every match row carries a value.

No data is changed. On PostgreSQL 11+ adding a NOT NULL column with a constant
default, or a nullable column without a default, does not rewrite the table.
Downgrade drops the five columns; job_postings' four can be rebuilt by the next
sync or the reviewed backfill, and job_content_hash is empty until analyses
write it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_job_normalization_metadata"
down_revision: str | Sequence[str] | None = "0004_analysis"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_CHECK_NAME = "ck_job_postings_normalization_version_non_negative"


def _is_sqlite() -> bool:
    return op.get_context().dialect.name == "sqlite"


def upgrade() -> None:
    # Plain ADD COLUMN, not batch mode: a SQLite batch rebuild would drop the
    # DESC from ix_job_postings_active_last_seen.
    op.add_column(
        "job_postings",
        sa.Column(
            "normalization_version",
            sa.SmallInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "job_postings", sa.Column("taxonomy_version", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "job_postings", sa.Column("normalized_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("job_postings", sa.Column("provider_remote", sa.Boolean(), nullable=True))
    op.add_column("job_matches", sa.Column("job_content_hash", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_job_postings_versions",
        "job_postings",
        ["normalization_version", "taxonomy_version"],
    )
    # SQLite cannot add a CHECK to an existing table without rebuilding it.
    # SQLite is only used for local development and tests; the model declares
    # the same constraint, and PostgreSQL enforces it.
    if not _is_sqlite():
        op.create_check_constraint(
            op.f(_CHECK_NAME),
            "job_postings",
            "normalization_version >= 0",
        )


def downgrade() -> None:
    if not _is_sqlite():
        op.drop_constraint(op.f(_CHECK_NAME), "job_postings", type_="check")
    op.drop_index("ix_job_postings_versions", table_name="job_postings")
    op.drop_column("job_matches", "job_content_hash")
    op.drop_column("job_postings", "provider_remote")
    op.drop_column("job_postings", "normalized_at")
    op.drop_column("job_postings", "taxonomy_version")
    op.drop_column("job_postings", "normalization_version")
