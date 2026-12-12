"""Profile persistence on a real PostgreSQL server (opt-in: ``pytest -m postgres``).

Skipped unless DEVREADY_TEST_POSTGRES_URL is set to a DIRECT URL of a
throwaway database (a Neon test branch or a local PostgreSQL) **already
upgraded to 0006_job_embeddings**. It never migrates anything.

Unlike the embeddings test these tests must commit, because they check how
separate transactions race. Each test uses its own random ``github_id`` and
login, and deletes those developer rows afterwards (snapshots and repositories
cascade), so the test branch is left as it was.
"""

from __future__ import annotations

import os
import random
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import create_db_engine
from app.models.developer import DeveloperProfile, ProfileSnapshot, Repository, RepositorySnapshot
from app.repositories.profile_repository import ProfileRepository
from app.services.github_profile_fetcher import FetchedProfile
from app.services.profile_service import ProfileService
from tests.integration.test_profiles_api import (
    TTL_MINUTES,
    Clock,
    FakeFetch,
    make_profile,
    make_repo,
    run_concurrently,
)

TEST_URL = os.environ.get("DEVREADY_TEST_POSTGRES_URL", "").strip()

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_URL, reason="DEVREADY_TEST_POSTGRES_URL is not set"),
]


class Account:
    """A GitHub identity no other row on the test branch uses."""

    def __init__(self) -> None:
        self.ids: list[int] = []
        self.login = f"devready-pgtest-{uuid.uuid4().hex[:10]}"

    def new_id(self) -> int:
        self.ids.append(random.randint(9_000_000_000, 9_999_999_999))
        return self.ids[-1]


@pytest.fixture
async def pg_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_db_engine(TEST_URL)
    try:
        async with engine.connect() as conn:
            revision = await conn.scalar(text("SELECT version_num FROM alembic_version"))
        if revision != "0006_job_embeddings":
            pytest.skip(f"test database is at {revision!r}, not 0006_job_embeddings")
        yield async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture
async def account(pg_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Account]:
    acct = Account()
    try:
        yield acct
    finally:
        if acct.ids:
            async with pg_factory() as session, session.begin():
                await session.execute(
                    delete(DeveloperProfile).where(DeveloperProfile.github_id.in_(acct.ids))
                )


async def counts(factory: async_sessionmaker[AsyncSession], ids: list[int]) -> dict[str, int]:
    """Row counts for the test's own developers only."""
    async with factory() as session:
        dev_ids = select(DeveloperProfile.id).where(DeveloperProfile.github_id.in_(ids))
        snap_ids = select(ProfileSnapshot.id).where(ProfileSnapshot.developer_id.in_(dev_ids))

        async def n(stmt: Any) -> int:
            return (await session.execute(stmt)).scalar_one()

        return {
            "developers": await n(select(func.count()).where(DeveloperProfile.github_id.in_(ids))),
            "repositories": await n(
                select(func.count()).where(Repository.developer_id.in_(dev_ids))
            ),
            "snapshots": await n(
                select(func.count()).where(ProfileSnapshot.developer_id.in_(dev_ids))
            ),
            "repo_snapshots": await n(
                select(func.count()).where(RepositorySnapshot.profile_snapshot_id.in_(snap_ids))
            ),
        }


async def test_snapshot_round_trips(
    pg_factory: async_sessionmaker[AsyncSession], account: Account
) -> None:
    profile = make_profile(login=account.login, github_id=account.new_id(), include_issues=True)

    async with pg_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(profile)
    async with pg_factory() as session:
        stored = await ProfileRepository(session).get_latest_snapshot(
            account.login.upper(), require_issues=True
        )

    assert stored is not None
    assert stored.profile.to_snapshot_dict() == profile.to_snapshot_dict()


async def test_many_concurrent_first_requests_create_one_developer(
    pg_factory: async_sessionmaker[AsyncSession], account: Account
) -> None:
    clock = Clock()
    fake_fetch = FakeFetch(clock, login=account.login, github_id=account.new_id())

    results = await run_concurrently(pg_factory, fake_fetch, clock, account.login, 5)

    assert [r.source.value for r in results] == ["fresh_fetch"] * 5
    assert await counts(pg_factory, account.ids) == {
        "developers": 1,
        "repositories": 2,
        "snapshots": 5,
        "repo_snapshots": 10,
    }


async def test_concurrent_refreshes_adding_a_repository_create_it_once(
    pg_factory: async_sessionmaker[AsyncSession], account: Account
) -> None:
    clock = Clock()
    github_id = account.new_id()
    async with pg_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(
            make_profile(login=account.login, github_id=github_id, repos=(make_repo("api", 1),))
        )
    clock.advance(minutes=TTL_MINUTES)
    fake_fetch = FakeFetch(
        clock,
        login=account.login,
        github_id=github_id,
        repos=(make_repo("api", 1), make_repo("new", 3)),
    )

    results = await run_concurrently(pg_factory, fake_fetch, clock, account.login, 3)

    assert [r.source.value for r in results] == ["fresh_fetch"] * 3
    assert await counts(pg_factory, account.ids) == {
        "developers": 1,
        "repositories": 2,
        "snapshots": 4,
        "repo_snapshots": 7,
    }


async def test_save_retries_once_after_a_concurrent_insert(
    pg_factory: async_sessionmaker[AsyncSession],
    account: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = Clock()
    fake_fetch = FakeFetch(clock, login=account.login, github_id=account.new_id())
    original = ProfileRepository.save_snapshot
    attempts: list[int] = []

    async def racing_save(self: ProfileRepository, profile: FetchedProfile) -> Any:
        attempts.append(1)
        if len(attempts) == 1:
            real_execute = self._session.execute

            async def execute_then_compete(*args: Any, **kwargs: Any) -> Any:
                result = await real_execute(*args, **kwargs)
                self._session.execute = real_execute  # type: ignore[method-assign]
                async with pg_factory() as other, other.begin():
                    await original(ProfileRepository(other), profile)
                return result

            self._session.execute = execute_then_compete  # type: ignore[method-assign]
        return await original(self, profile)

    monkeypatch.setattr(ProfileRepository, "save_snapshot", racing_save)

    async with pg_factory() as session:
        result = await ProfileService(
            session, fake_fetch, ttl=timedelta(minutes=TTL_MINUTES), clock=clock
        ).get_profile(account.login)

    assert result.profile.username == account.login
    assert len(attempts) == 2
    assert (await counts(pg_factory, account.ids))["developers"] == 1
    assert (await counts(pg_factory, account.ids))["snapshots"] == 2


async def test_username_given_to_another_account_moves_to_the_new_row(
    pg_factory: async_sessionmaker[AsyncSession], account: Account
) -> None:
    old_id, new_id = account.new_id(), account.new_id()
    async with pg_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(
            make_profile(login=account.login, github_id=old_id)
        )
    async with pg_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(
            make_profile(login=account.login, github_id=new_id)
        )

    async with pg_factory() as session:
        rows = dict(
            (
                await session.execute(
                    select(DeveloperProfile.github_id, DeveloperProfile.github_username).where(
                        DeveloperProfile.github_id.in_(account.ids)
                    )
                )
            ).all()
        )
        stored = await ProfileRepository(session).get_latest_snapshot(
            account.login, require_issues=False
        )
    assert rows == {old_id: None, new_id: account.login}
    assert stored is not None and stored.profile.user.id == new_id
