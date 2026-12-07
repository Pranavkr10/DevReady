"""SQLAlchemy ORM model for persisted external job postings."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class JobPosting(Base):
    """Normalized job posting persisted from external job providers."""

    __tablename__ = "job_postings"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "external_id",
            name="uq_job_postings_source_external_id",
        ),
        Index("ix_job_postings_active_expires", "is_expired", "expires_at"),
        Index("ix_job_postings_versions", "normalization_version", "taxonomy_version"),
        CheckConstraint("normalization_version >= 0", name="normalization_version_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # SHA-256 of normalized company|title|location|description. Catches the same
    # listing re-posted under a new external_id (or mirrored by another source).
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False, default="Unknown")
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_remote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    employment_types: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    description_raw: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description_clean: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    required_skills: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    preferred_skills: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    salary_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    salary_max: Mapped[float | None] = mapped_column(Float, nullable=True)

    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    is_expired: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
    )

    # Normalization metadata (migration 0005). normalization_version 0 and a
    # NULL taxonomy_version mean the row predates versioning and is stale.
    normalization_version: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    taxonomy_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    normalized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # The provider's raw ``remote`` flag; is_remote is DevReady's inference.
    provider_remote: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


# Active-job listing: WHERE is_expired = false ORDER BY last_seen_at DESC
# (JobRepository.list_postings and list_active_postings).
Index(
    "ix_job_postings_active_last_seen",
    JobPosting.is_expired,
    JobPosting.last_seen_at.desc(),
)
