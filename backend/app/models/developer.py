"""Developer identity and point-in-time GitHub snapshots.

History model:

- ``developer_profiles``: one row per GitHub account, keyed by the stable
  ``github_id``. Holds current display fields and ``last_fetched_at`` (the cache
  rule input).
- ``profile_snapshots``: one row per successful GitHub fetch (the 5.1
  ``FetchedProfile`` metadata and user payload). Never overwritten.
- ``repositories``: one row per GitHub repository a developer owns (identity).
- ``repository_snapshots``: one row per repository per fetch (the 5.1
  ``FetchedRepository`` contents). Analysis runs point at the profile snapshot
  they used, so old analyses keep their exact evidence after later fetches.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.db_types import JSONType, UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.analysis import AnalysisRun, DeveloperSkill


class DeveloperProfile(Base):
    """A GitHub account. ``github_id`` survives renames; the username may not.

    ``github_username`` is stored lower-cased (GitHub usernames are
    case-insensitive) and is nullable: if GitHub reassigns a username to a
    different account, the stale row's username is cleared and its github_id
    keeps identifying it. ``display_login`` keeps GitHub's casing.
    """

    __tablename__ = "developer_profiles"
    __table_args__ = (
        CheckConstraint(
            "github_username IS NULL OR github_username = lower(github_username)",
            name="github_username_lowercase",
        ),
        CheckConstraint("public_repos_count >= 0", name="public_repos_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    github_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    # The unique constraint also provides the lookup index on both databases.
    github_username: Mapped[str | None] = mapped_column(String(39), nullable=True, unique=True)
    display_login: Mapped[str] = mapped_column(String(39), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_repos_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    snapshots: Mapped[list[ProfileSnapshot]] = relationship(
        back_populates="developer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="desc(ProfileSnapshot.fetched_at)",
        lazy="raise",
    )
    repositories: Mapped[list[Repository]] = relationship(
        back_populates="developer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Repository.name",
        lazy="raise",
    )
    skills: Mapped[list[DeveloperSkill]] = relationship(
        back_populates="developer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    analysis_runs: Mapped[list[AnalysisRun]] = relationship(
        back_populates="developer",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="desc(AnalysisRun.created_at)",
        lazy="raise",
    )


class ProfileSnapshot(Base):
    """One successful GitHub fetch. Identity is the UUID; not unique by time."""

    __tablename__ = "profile_snapshots"
    __table_args__ = (
        CheckConstraint("attempted_repo_count >= 0", name="attempted_repo_count_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    developer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("developer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_partial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempted_repo_count: Mapped[int] = mapped_column(Integer, nullable=False)
    include_issues: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fetch_failures: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    user_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    developer: Mapped[DeveloperProfile] = relationship(back_populates="snapshots", lazy="raise")
    repository_snapshots: Mapped[list[RepositorySnapshot]] = relationship(
        back_populates="profile_snapshot",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RepositorySnapshot.position",
        lazy="raise",
    )


# Latest snapshot per developer (cache checks, stale fallback). Not unique:
# snapshot identity is the UUID.
Index(
    "ix_profile_snapshots_developer_fetched",
    ProfileSnapshot.developer_id,
    ProfileSnapshot.fetched_at.desc(),
)


class Repository(Base):
    """Identity of a GitHub repository owned by a developer."""

    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("developer_id", "github_repo_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    developer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("developer_profiles.id", ondelete="CASCADE"), nullable=False
    )
    github_repo_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_fork: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)

    developer: Mapped[DeveloperProfile] = relationship(back_populates="repositories", lazy="raise")
    snapshots: Mapped[list[RepositorySnapshot]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class RepositorySnapshot(Base):
    """A repository's contents as fetched in one profile snapshot.

    ``name``/``full_name``/``html_url`` are copied at fetch time so evidence in
    old analyses still shows what the repository was called then, and the 5.1
    ``FetchedRepository`` can be rebuilt losslessly.
    """

    __tablename__ = "repository_snapshots"
    __table_args__ = (
        UniqueConstraint("profile_snapshot_id", "repository_id"),
        UniqueConstraint("profile_snapshot_id", "position"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    profile_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profile_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_language: Mapped[str | None] = mapped_column(String(64), nullable=True)
    languages_bytes: Mapped[dict[str, int]] = mapped_column(JSONType, nullable=False, default=dict)
    # Raw manifest text keyed by filename, e.g. {"requirements.txt": "..."}.
    detected_manifests: Mapped[dict[str, str]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    topics: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    stars_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    forks_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    default_branch: Mapped[str] = mapped_column(String(255), nullable=False, default="main")
    readme_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    readme_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # None = issues were not fetched; [] = fetched, none open.
    open_issues: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONType, nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    latest_commit_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    profile_snapshot: Mapped[ProfileSnapshot] = relationship(
        back_populates="repository_snapshots", lazy="raise"
    )
    repository: Mapped[Repository] = relationship(back_populates="snapshots", lazy="raise")
