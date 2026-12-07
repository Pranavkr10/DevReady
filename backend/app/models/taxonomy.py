"""Normalized skill taxonomy and job-to-skill links.

``app/data/skills_taxonomy.json`` stays the source of truth for skills and
aliases. These tables are a synchronized copy (sync command lands in Phase 5.3),
so taxonomy edits never need a schema migration.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.db_types import UTCDateTime, utcnow
from app.services.alias_policy import MatchPolicy

if TYPE_CHECKING:
    from app.models.job import JobPosting

REQUIREMENT_TYPES = ("required", "preferred")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Skill(Base):
    """A canonical skill, e.g. "FastAPI" in category "backend_frameworks"."""

    __tablename__ = "skills"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    aliases: Mapped[list[SkillAlias]] = relationship(
        back_populates="skill",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SkillAlias.normalized_alias",
        lazy="raise",
    )


class SkillAlias(Base):
    """A term that resolves to a skill, with how it may be matched in free text.

    The canonical name itself is stored as an alias with ``is_canonical=True`` so
    its ``match_policy`` applies too. ``normalized_alias`` is globally unique:
    one term never resolves to two skills.
    """

    __tablename__ = "skill_aliases"
    __table_args__ = (
        CheckConstraint(
            _in_list("match_policy", tuple(p.value for p in MatchPolicy)),
            name="match_policy",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias: Mapped[str] = mapped_column(String(100), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    is_canonical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    match_policy: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MatchPolicy.STANDARD.value
    )

    skill: Mapped[Skill] = relationship(back_populates="aliases", lazy="raise")


class JobSkill(Base):
    """Normalized copy of a job's required/preferred skills.

    ``job_postings.required_skills`` / ``preferred_skills`` remain the matcher's
    input; ``JobRepository`` will write these rows in the same transaction
    (Phase 5.3) so both representations always agree.
    """

    __tablename__ = "job_skills"
    __table_args__ = (
        UniqueConstraint("job_id", "skill_id"),
        CheckConstraint(_in_list("requirement_type", REQUIREMENT_TYPES), name="requirement_type"),
        CheckConstraint("weight >= 0", name="weight_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_postings.id", ondelete="CASCADE"), nullable=False
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("skills.id"), nullable=False, index=True)
    requirement_type: Mapped[str] = mapped_column(String(16), nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)

    job: Mapped[JobPosting] = relationship(lazy="raise")
    skill: Mapped[Skill] = relationship(lazy="raise")
