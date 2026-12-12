"""Persistence of GitHub profile snapshots (tables from migration 0003).

Reads and writes go through explicit queries only: every relationship on these
models is ``lazy="raise"``. Rows are converted to and from ``FetchedProfile``
through the fetcher's own snapshot dict format, so there is one serialization
of a profile, not two.

Snapshots are insert-only. Saving a new fetch never changes an earlier snapshot,
and nothing is written when a fetch fails.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.developer import DeveloperProfile, ProfileSnapshot, Repository, RepositorySnapshot
from app.services.github_profile_fetcher import (
    PACKAGE_JSON_PATH,
    REQUIREMENTS_TXT_PATH,
    FetchedProfile,
    SnapshotFormatError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StoredProfile:
    """A snapshot read back from the database."""

    snapshot_id: uuid.UUID
    profile: FetchedProfile


class ProfileRepository:
    """Load and save profile snapshots. Runs in the caller's transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_latest_snapshot(
        self, username: str, *, require_issues: bool
    ) -> StoredProfile | None:
        """The newest snapshot for ``username`` that can serve the request.

        A snapshot fetched without issues never serves a request that needs
        them; one fetched with issues serves both kinds. Returns ``None`` when
        there is no such snapshot or it can't be read back (for example, an
        unknown snapshot schema version): the caller then fetches again.
        """
        stmt = (
            select(ProfileSnapshot)
            .join(DeveloperProfile, ProfileSnapshot.developer_id == DeveloperProfile.id)
            .where(DeveloperProfile.github_username == username.lower())
            .order_by(ProfileSnapshot.fetched_at.desc(), ProfileSnapshot.created_at.desc())
            .limit(1)
        )
        if require_issues:
            stmt = stmt.where(ProfileSnapshot.include_issues.is_(True))
        snapshot = (await self._session.execute(stmt)).scalar_one_or_none()
        if snapshot is None:
            return None

        rows = (
            await self._session.execute(
                select(RepositorySnapshot, Repository.github_repo_id)
                .join(Repository, RepositorySnapshot.repository_id == Repository.id)
                .where(RepositorySnapshot.profile_snapshot_id == snapshot.id)
                .order_by(RepositorySnapshot.position)
            )
        ).all()

        try:
            profile = FetchedProfile.from_snapshot_dict(
                {
                    "schema_version": snapshot.schema_version,
                    "fetched_at": _iso(snapshot.fetched_at),
                    "include_issues": snapshot.include_issues,
                    "attempted_repo_count": snapshot.attempted_repo_count,
                    "failures": snapshot.fetch_failures,
                    "user": snapshot.user_payload,
                    "repos": [_repo_dict(repo_snap, repo_id) for repo_snap, repo_id in rows],
                }
            )
        except SnapshotFormatError:
            logger.warning(
                "Ignoring unreadable profile snapshot %s; it will be fetched again.",
                snapshot.id,
            )
            return None
        return StoredProfile(snapshot_id=snapshot.id, profile=profile)

    async def save_snapshot(self, profile: FetchedProfile) -> uuid.UUID:
        """Insert one snapshot and its repository rows; return the snapshot id.

        Creates or updates the developer (keyed by the stable ``github_id``) and
        the repository identities. Flushes but does not commit. A concurrent
        writer creating the same developer or repository raises
        ``IntegrityError`` from the flush; the caller retries in a new
        transaction, which then finds the committed rows.
        """
        data = profile.to_snapshot_dict()
        user = profile.user
        username = user.login.lower()

        developer = (
            await self._session.execute(
                select(DeveloperProfile).where(DeveloperProfile.github_id == user.id)
            )
        ).scalar_one_or_none()

        # GitHub can hand a username to a different account. The old row keeps its
        # github_id (and its history) but gives the username up.
        previous_holders = (
            (
                await self._session.execute(
                    select(DeveloperProfile).where(
                        DeveloperProfile.github_username == username,
                        DeveloperProfile.github_id != user.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        released = False
        for holder in previous_holders:
            holder.github_username = None
            released = True
        if released:
            await self._session.flush()

        if developer is None:
            developer = DeveloperProfile(github_id=user.id)
            self._session.add(developer)
        developer.github_username = username
        developer.display_login = user.login
        developer.avatar_url = user.avatar_url
        developer.bio = user.bio
        developer.public_repos_count = max(user.public_repos, 0)
        if developer.last_fetched_at is None or profile.fetched_at > developer.last_fetched_at:
            developer.last_fetched_at = profile.fetched_at
        await self._session.flush()

        repositories = await self._upsert_repositories(developer.id, profile)

        snapshot = ProfileSnapshot(
            developer_id=developer.id,
            fetched_at=profile.fetched_at,
            schema_version=profile.schema_version,
            is_partial=profile.is_partial,
            attempted_repo_count=profile.attempted_repo_count,
            include_issues=profile.include_issues,
            fetch_failures=data["failures"],
            user_payload=data["user"],
        )
        self._session.add(snapshot)
        await self._session.flush()

        for position, (repo, repo_data) in enumerate(
            zip(profile.repos, data["repos"], strict=True)
        ):
            manifests = {
                filename: text
                for filename, text in (
                    (REQUIREMENTS_TXT_PATH, repo.requirements_txt),
                    (PACKAGE_JSON_PATH, repo.package_json),
                )
                if text is not None
            }
            self._session.add(
                RepositorySnapshot(
                    profile_snapshot_id=snapshot.id,
                    repository_id=repositories[repo.github_repo_id].id,
                    position=position,
                    name=repo.name,
                    full_name=repo.full_name or None,
                    html_url=repo.html_url or None,
                    description=repo.description,
                    primary_language=repo.primary_language,
                    languages_bytes=repo_data["languages"],
                    detected_manifests=manifests,
                    topics=repo_data["topics"],
                    stars_count=repo.stars,
                    forks_count=repo.forks,
                    default_branch=repo.default_branch,
                    readme_excerpt=repo.readme,
                    readme_truncated=repo.readme_truncated,
                    open_issues=repo_data["open_issues"],
                    pushed_at=repo.pushed_at,
                    latest_commit_at=repo.latest_commit_at,
                )
            )
        await self._session.flush()
        return snapshot.id

    async def _upsert_repositories(
        self, developer_id: uuid.UUID, profile: FetchedProfile
    ) -> dict[int, Repository]:
        repo_ids = [repo.github_repo_id for repo in profile.repos]
        existing: dict[int, Repository] = {}
        if repo_ids:
            existing = {
                row.github_repo_id: row
                for row in (
                    await self._session.execute(
                        select(Repository).where(
                            Repository.developer_id == developer_id,
                            Repository.github_repo_id.in_(repo_ids),
                        )
                    )
                ).scalars()
            }
        for repo in profile.repos:
            row = existing.get(repo.github_repo_id)
            if row is None:
                row = Repository(
                    developer_id=developer_id,
                    github_repo_id=repo.github_repo_id,
                    first_seen_at=profile.fetched_at,
                    last_seen_at=profile.fetched_at,
                )
                self._session.add(row)
                existing[repo.github_repo_id] = row
            row.name = repo.name
            row.full_name = repo.full_name or None
            row.html_url = repo.html_url or None
            # GitHubClient.get_repositories excludes forks, so a stored repository
            # is never a fork.
            row.is_fork = False
            if profile.fetched_at > row.last_seen_at:
                row.last_seen_at = profile.fetched_at
        await self._session.flush()
        return existing


def _repo_dict(snap: RepositorySnapshot, github_repo_id: int) -> dict[str, Any]:
    """A ``FetchedRepository.to_dict()``-shaped dict rebuilt from a stored row."""
    manifests: Mapping[str, str] = snap.detected_manifests or {}
    return {
        "github_repo_id": github_repo_id,
        "name": snap.name,
        "full_name": snap.full_name,
        "html_url": snap.html_url,
        "description": snap.description,
        "primary_language": snap.primary_language,
        "languages": snap.languages_bytes,
        "topics": snap.topics,
        "stars": snap.stars_count,
        "forks": snap.forks_count,
        "default_branch": snap.default_branch,
        "pushed_at": _iso(snap.pushed_at),
        "latest_commit_at": _iso(snap.latest_commit_at),
        "readme": snap.readme_excerpt,
        "readme_truncated": snap.readme_truncated,
        "requirements_txt": manifests.get(REQUIREMENTS_TXT_PATH),
        "package_json": manifests.get(PACKAGE_JSON_PATH),
        "open_issues": snap.open_issues,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
