"""GET /api/v1/profiles/{username}: cache, persistence, fallback and errors.

Runs against a throwaway SQLite database built by the real Alembic migrations
(``migrated_db_url``). GitHub is replaced by a fake fetch function, so no test
touches the network, Neon or a real token.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_clock, get_fetch_rate_limiter, get_profile_fetch
from app.clients.github_client import GitHubIssue
from app.core.config import settings
from app.core.database import create_db_engine, get_db_session
from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ConfigurationError,
    ExternalAPIError,
    InvalidResponseError,
)
from app.main import app
from app.models.developer import DeveloperProfile, ProfileSnapshot, Repository, RepositorySnapshot
from app.repositories.profile_repository import ProfileRepository
from app.schemas.profiles import ProfileOverviewResponse
from app.services.github_profile_fetcher import (
    FetchedProfile,
    FetchedRepository,
    GitHubProfileIncompleteError,
    GitHubUserSnapshot,
    RepoFetchFailure,
)
from app.services.profile_service import ProfileService
from app.services.rate_limit import FetchRateLimiter

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
TTL_MINUTES = 15


# --- builders ----------------------------------------------------------------


def make_user(login: str = "Octo", github_id: int = 42) -> GitHubUserSnapshot:
    return GitHubUserSnapshot(
        id=github_id,
        login=login,
        name="Octo Cat",
        avatar_url="https://avatars.example/42",
        html_url=f"https://github.com/{login}",
        bio="Builds things",
        company=None,
        location="Pune",
        public_repos=2,
        followers=10,
        following=2,
        created_at=datetime(2015, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 11, 30, 8, 0, tzinfo=UTC),
    )


def make_repo(
    name: str = "api",
    repo_id: int = 1,
    *,
    with_issues: bool = False,
    pushed_days_ago: int = 3,
) -> FetchedRepository:
    issues = (
        (
            GitHubIssue(
                id=900 + repo_id,
                number=1,
                title="Add caching",
                state="open",
                html_url=f"https://github.com/Octo/{name}/issues/1",
                labels=["enhancement"],
                created_at="2026-11-01T00:00:00Z",
                updated_at="2026-11-02T00:00:00Z",
            ),
        )
        if with_issues
        else None
    )
    return FetchedRepository(
        github_repo_id=repo_id,
        name=name,
        full_name=f"Octo/{name}",
        html_url=f"https://github.com/Octo/{name}",
        description="A FastAPI service",
        primary_language="Python",
        languages={"Python": 12000, "Dockerfile": 300},
        topics=("fastapi", "api"),
        stars=5,
        forks=1,
        default_branch="main",
        pushed_at=T0 - timedelta(days=pushed_days_ago),
        latest_commit_at=T0 - timedelta(days=pushed_days_ago),
        readme="# API\nBuilt with FastAPI and PostgreSQL.",
        readme_truncated=False,
        requirements_txt="fastapi==0.1\nsqlalchemy==2.0\n",
        package_json=None,
        open_issues=issues,
    )


def make_profile(
    *,
    login: str = "Octo",
    github_id: int = 42,
    fetched_at: datetime = T0,
    include_issues: bool = False,
    repos: tuple[FetchedRepository, ...] | None = None,
    failures: tuple[RepoFetchFailure, ...] = (),
) -> FetchedProfile:
    if repos is None:
        repos = (
            make_repo("api", 1, with_issues=include_issues),
            make_repo("web", 2, with_issues=include_issues, pushed_days_ago=200),
        )
    return FetchedProfile(
        user=make_user(login, github_id),
        repos=repos,
        fetched_at=fetched_at,
        attempted_repo_count=len(repos) + len({f.repo_name for f in failures}),
        failures=failures,
        include_issues=include_issues,
    )


# --- fakes and fixtures ------------------------------------------------------


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class FakeFetch:
    """Stands in for ``fetch_github_profile``; returns or raises queued outcomes."""

    def __init__(self, clock: Clock, **profile_kwargs: Any) -> None:
        self._clock = clock
        self.profile_kwargs = profile_kwargs  # passed to make_profile for default outcomes
        self.calls: list[tuple[str, bool]] = []
        self.outcomes: list[FetchedProfile | Exception] = []
        self.gate: asyncio.Event | None = None

    async def __call__(self, username: str, include_issues: bool) -> FetchedProfile:
        self.calls.append((username, include_issues))
        if self.gate is not None:
            await self.gate.wait()
        outcome = (
            self.outcomes.pop(0)
            if self.outcomes
            else make_profile(
                fetched_at=self._clock(), include_issues=include_issues, **self.profile_kwargs
            )
        )
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
async def session_factory(migrated_db_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_db_engine(migrated_db_url)
    yield async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fake_fetch(clock: Clock) -> FakeFetch:
    return FakeFetch(clock)


class Limiter:
    """The limiter the app uses in a test: unlimited unless a test sets ``current``."""

    def __init__(self) -> None:
        self.current = FetchRateLimiter(per_client=0, global_limit=0, window_seconds=3600)
        self.now = 0.0

    def set(self, *, per_client: int, global_limit: int = 0) -> None:
        self.current = FetchRateLimiter(
            per_client=per_client,
            global_limit=global_limit,
            window_seconds=3600,
            clock=lambda: self.now,
        )


@pytest.fixture
def limiter() -> Limiter:
    return Limiter()


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    fake_fetch: FakeFetch,
    clock: Clock,
    limiter: Limiter,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setattr(settings, "PROFILE_CACHE_TTL_MINUTES", TTL_MINUTES)

    async def session_override() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_profile_fetch] = lambda: fake_fetch
    app.dependency_overrides[get_clock] = lambda: clock
    app.dependency_overrides[get_fetch_rate_limiter] = lambda: limiter.current
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http:
            yield http
    finally:
        app.dependency_overrides.clear()


async def count(factory: async_sessionmaker[AsyncSession], model: Any) -> int:
    async with factory() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def get(http: httpx.AsyncClient, path: str, **params: Any) -> httpx.Response:
    return await http.get(f"/api/v1/profiles/{path}", params=params)


# --- success, cache hit, cache miss -----------------------------------------


async def test_first_request_fetches_persists_and_matches_schema(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    response = await get(client, "Octo")

    assert response.status_code == 200
    body = response.json()
    ProfileOverviewResponse.model_validate(body)
    assert body["cache_status"] == "fresh"
    assert body["user"]["login"] == "Octo"
    assert body["include_issues"] is False
    assert body["is_partial"] is False
    assert body["attempted_repo_count"] == 2
    assert [r["name"] for r in body["repos"]] == ["api", "web"]
    assert set(body["repos"][0]) == {
        "name",
        "html_url",
        "description",
        "language",
        "topics",
        "stargazers_count",
        "forks_count",
        "pushed_at",
        "analysis",
    }
    api_analysis = body["repos"][0]["analysis"]
    assert api_analysis["activity_status"] == "active"
    assert {"FastAPI", "Python"} <= set(api_analysis["detected_skills"])
    assert body["repos"][1]["analysis"]["activity_status"] == "dormant"
    assert body["language_distribution"]["Python"] == 24000
    assert body["commit_recency_days"] == 3
    assert fake_fetch.calls == [("Octo", False)]

    assert await count(session_factory, DeveloperProfile) == 1
    assert await count(session_factory, ProfileSnapshot) == 1
    assert await count(session_factory, Repository) == 2
    assert await count(session_factory, RepositorySnapshot) == 2
    async with session_factory() as session:
        developer = (await session.execute(select(DeveloperProfile))).scalar_one()
    assert developer.github_username == "octo"
    assert developer.display_login == "Octo"
    assert developer.last_fetched_at == T0


async def test_request_within_ttl_is_served_from_cache(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Clock,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = (await get(client, "Octo")).json()
    clock.advance(minutes=TTL_MINUTES - 1)

    response = await get(client, "octo")  # usernames are case-insensitive

    assert response.status_code == 200
    second = response.json()
    assert second["cache_status"] == "cached"
    assert second["fetched_at"] == first["fetched_at"]
    assert second["repos"] == first["repos"]
    assert len(fake_fetch.calls) == 1
    assert await count(session_factory, ProfileSnapshot) == 1


async def test_expired_cache_fetches_again_and_keeps_the_old_snapshot(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Clock,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await get(client, "Octo")
    clock.advance(minutes=TTL_MINUTES)  # an age equal to the TTL is expired

    response = await get(client, "Octo")

    assert response.json()["cache_status"] == "fresh"
    assert len(fake_fetch.calls) == 2
    async with session_factory() as session:
        fetched = (
            (await session.execute(select(ProfileSnapshot.fetched_at).order_by("fetched_at")))
            .scalars()
            .all()
        )
    assert fetched == [T0, T0 + timedelta(minutes=TTL_MINUTES)]
    assert await count(session_factory, Repository) == 2  # identities reused


async def test_refresh_bypasses_a_fresh_cache(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    await get(client, "Octo")

    response = await get(client, "Octo", refresh="true")

    assert response.json()["cache_status"] == "fresh"
    assert len(fake_fetch.calls) == 2


async def test_snapshot_without_issues_never_serves_an_issues_request(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    await get(client, "Octo")  # stored without issues

    with_issues = await get(client, "Octo", include_issues="true")

    assert with_issues.json()["cache_status"] == "fresh"
    assert with_issues.json()["include_issues"] is True
    assert with_issues.json()["repos"][0]["analysis"]["open_issue_count"] == 1
    assert fake_fetch.calls == [("Octo", False), ("Octo", True)]

    # The newer snapshot has issues, so it also serves a request without them.
    without_issues = await get(client, "Octo")
    assert without_issues.json()["cache_status"] == "cached"
    assert len(fake_fetch.calls) == 2


async def test_partial_profile_is_returned_and_stored(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Clock,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    failure = RepoFetchFailure(
        repo_name="web", operation="readme", error_type="ExternalAPIError", status_code=500
    )
    fake_fetch.outcomes.append(make_profile(failures=(failure,)))

    body = (await get(client, "Octo")).json()

    assert body["is_partial"] is True
    clock.advance(minutes=1)
    cached = (await get(client, "Octo")).json()
    assert cached["cache_status"] == "cached"
    assert cached["is_partial"] is True
    async with session_factory() as session:
        snapshot = (await session.execute(select(ProfileSnapshot))).scalar_one()
    assert snapshot.fetch_failures == [failure.to_dict()]


async def test_profile_without_repositories(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, clock: Clock
) -> None:
    fake_fetch.outcomes.append(make_profile(repos=()))

    body = (await get(client, "Octo")).json()

    assert body["repos"] == []
    assert body["attempted_repo_count"] == 0
    assert body["language_distribution"] == {}
    assert body["commit_recency_days"] is None
    clock.advance(minutes=1)
    assert (await get(client, "Octo")).json()["cache_status"] == "cached"


# --- stale fallback ------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        APIRateLimitError("limit", provider="GitHub", status_code=403, retry_after=60),
        APITimeoutError("slow", provider="GitHub"),
        ExternalAPIError("boom", provider="GitHub", status_code=502),
        ExternalAPIError("network", provider="GitHub", status_code=None),
        GitHubProfileIncompleteError(attempted=4, failed=3),
    ],
    ids=["rate_limit", "timeout", "http_5xx", "network", "incomplete"],
)
async def test_temporary_failure_serves_the_stored_snapshot_as_stale(
    error: Exception,
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Clock,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = (await get(client, "Octo")).json()
    clock.advance(hours=2)
    fake_fetch.outcomes.append(error)

    response = await get(client, "Octo")

    assert response.status_code == 200
    body = response.json()
    assert body["cache_status"] == "stale"
    assert body["fetched_at"] == first["fetched_at"]  # keeps its real age
    assert await count(session_factory, ProfileSnapshot) == 1
    async with session_factory() as session:
        developer = (await session.execute(select(DeveloperProfile))).scalar_one()
    assert developer.last_fetched_at == T0


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (
            APINotFoundError("gone", provider="GitHub", status_code=404),
            404,
            "github_user_not_found",
        ),
        (
            APIAuthenticationError("bad", provider="GitHub", status_code=401),
            503,
            "github_unavailable",
        ),
        (InvalidResponseError("junk", provider="GitHub"), 502, "github_upstream_error"),
        (
            ExternalAPIError("forbidden", provider="GitHub", status_code=403),
            502,
            "github_upstream_error",
        ),
        (ConfigurationError("no token"), 503, "github_unavailable"),
    ],
    ids=["not_found", "auth", "malformed", "other_4xx", "no_token"],
)
async def test_permanent_failure_never_falls_back(
    error: Exception,
    status: int,
    code: str,
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Clock,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await get(client, "Octo")
    clock.advance(hours=2)
    fake_fetch.outcomes.append(error)

    response = await get(client, "Octo")

    assert response.status_code == status
    assert response.json()["code"] == code
    assert await count(session_factory, ProfileSnapshot) == 1  # nothing overwritten


async def test_stale_fallback_needs_a_compatible_snapshot(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, clock: Clock
) -> None:
    await get(client, "Octo")  # without issues
    fake_fetch.outcomes.append(APITimeoutError("slow", provider="GitHub"))

    response = await get(client, "Octo", include_issues="true")

    assert response.status_code == 504


# --- errors without a snapshot -------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (
            APINotFoundError("gone", provider="GitHub", status_code=404),
            404,
            "github_user_not_found",
        ),
        (APITimeoutError("slow", provider="GitHub"), 504, "github_timeout"),
        (GitHubProfileIncompleteError(attempted=4, failed=3), 502, "github_profile_incomplete"),
        (
            ExternalAPIError("boom", provider="GitHub", status_code=503),
            502,
            "github_upstream_error",
        ),
        (
            APIAuthenticationError("bad", provider="GitHub", status_code=401),
            503,
            "github_unavailable",
        ),
    ],
    ids=["not_found", "timeout", "incomplete", "upstream", "auth"],
)
async def test_fetch_errors_map_to_http_errors_and_store_nothing(
    error: Exception,
    status: int,
    code: str,
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_fetch.outcomes.append(error)

    response = await get(client, "Octo")

    assert response.status_code == status
    assert response.json() == {"detail": response.json()["detail"], "code": code}
    assert await count(session_factory, DeveloperProfile) == 0
    assert await count(session_factory, ProfileSnapshot) == 0


async def test_rate_limit_returns_retry_after(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    fake_fetch.outcomes.append(
        APIRateLimitError("limit", provider="GitHub", status_code=429, retry_after=120)
    )

    response = await get(client, "Octo")

    assert response.status_code == 429
    assert response.json()["code"] == "github_rate_limited"
    assert response.headers["Retry-After"] == "120"


async def test_upstream_text_and_tokens_never_reach_the_response_or_logs(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "ghp_SECRETTOKEN123"
    fake_fetch.outcomes.append(
        ExternalAPIError(
            f"GitHub API error (HTTP 500): token {secret} at https://api.github.com/x",
            provider="GitHub",
            status_code=500,
        )
    )

    with caplog.at_level(logging.DEBUG):
        response = await get(client, "Octo")

    assert response.status_code == 502
    assert secret not in response.text
    assert "api.github.com" not in response.text
    assert secret not in caplog.text


@pytest.mark.parametrize(
    "username", ["-octo", "octo_cat", "octo.cat", "a" * 40, "oc to", "octo%2Fcat"]
)
async def test_invalid_username_is_rejected_before_any_fetch(
    username: str, client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    response = await get(client, username)

    assert response.status_code in (404, 422)  # an encoded "/" never reaches the route
    if response.status_code == 422:
        assert response.json() == {
            "detail": "That isn't a valid GitHub username.",
            "code": "invalid_username",
        }
    assert fake_fetch.calls == []


# --- persistence and concurrency ---------------------------------------------


async def test_snapshot_round_trips_through_the_database(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    failure = RepoFetchFailure(
        repo_name="web", operation="languages", error_type="APITimeoutError", status_code=None
    )
    profile = make_profile(include_issues=True, failures=(failure,))
    profile = replace(
        profile,
        repos=(
            profile.repos[0],
            replace(profile.repos[1], requirements_txt=None, package_json='{"name": "web"}'),
        ),
    )

    async with session_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(profile)
    async with session_factory() as session:
        stored = await ProfileRepository(session).get_latest_snapshot("OCTO", require_issues=True)

    assert stored is not None
    assert stored.profile.to_snapshot_dict() == profile.to_snapshot_dict()


async def test_username_given_to_another_account_moves_to_the_new_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(make_profile(github_id=1))
    async with session_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(make_profile(github_id=2))

    async with session_factory() as session:
        rows = dict(
            (
                await session.execute(
                    select(DeveloperProfile.github_id, DeveloperProfile.github_username)
                )
            ).all()
        )
        stored = await ProfileRepository(session).get_latest_snapshot("octo", require_issues=False)
    assert rows == {1: None, 2: "octo"}
    assert stored is not None and stored.profile.user.id == 2


async def run_concurrently(
    factory: async_sessionmaker[AsyncSession],
    fake_fetch: FakeFetch,
    clock: Clock,
    username: str,
    requests: int,
) -> list[Any]:
    """Run ``requests`` profile requests, each in its own session, so that all of
    them have read the cache and are fetching before any saves (the worst case)."""
    fake_fetch.gate = asyncio.Event()
    started = len(fake_fetch.calls)

    async def one() -> Any:
        async with factory() as session:
            service = ProfileService(
                session, fake_fetch, ttl=timedelta(minutes=TTL_MINUTES), clock=clock
            )
            return await service.get_profile(username)

    async def release_when_all_are_fetching() -> None:
        while len(fake_fetch.calls) < started + requests:
            await asyncio.sleep(0.01)
        assert fake_fetch.gate is not None
        fake_fetch.gate.set()

    *results, _ = await asyncio.gather(
        *(one() for _ in range(requests)), release_when_all_are_fetching()
    )
    fake_fetch.gate = None
    return results


async def test_many_concurrent_first_requests_create_one_developer(
    session_factory: async_sessionmaker[AsyncSession], fake_fetch: FakeFetch, clock: Clock
) -> None:
    results = await run_concurrently(session_factory, fake_fetch, clock, "Octo", 5)

    assert [r.source.value for r in results] == ["fresh_fetch"] * 5
    assert await count(session_factory, DeveloperProfile) == 1
    assert await count(session_factory, Repository) == 2
    assert await count(session_factory, ProfileSnapshot) == 5
    assert await count(session_factory, RepositorySnapshot) == 10


async def test_concurrent_refreshes_adding_a_new_repository_create_it_once(
    session_factory: async_sessionmaker[AsyncSession], fake_fetch: FakeFetch, clock: Clock
) -> None:
    async with session_factory() as session, session.begin():
        await ProfileRepository(session).save_snapshot(make_profile(repos=(make_repo("api", 1),)))
    clock.advance(minutes=TTL_MINUTES)  # expired: every request fetches
    fake_fetch.profile_kwargs = {"repos": (make_repo("api", 1), make_repo("new", 3))}

    results = await run_concurrently(session_factory, fake_fetch, clock, "Octo", 3)

    assert [r.source.value for r in results] == ["fresh_fetch"] * 3
    assert await count(session_factory, DeveloperProfile) == 1
    assert await count(session_factory, Repository) == 2
    assert await count(session_factory, ProfileSnapshot) == 4


async def test_concurrent_first_requests_both_succeed_with_one_developer(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_fetch.gate = asyncio.Event()

    async def release_when_both_are_fetching() -> None:
        while len(fake_fetch.calls) < 2:
            await asyncio.sleep(0.01)
        fake_fetch.gate.set()

    first, second, _ = await asyncio.gather(
        get(client, "Octo"), get(client, "octo"), release_when_both_are_fetching()
    )

    assert (first.status_code, second.status_code) == (200, 200)
    assert {first.json()["cache_status"], second.json()["cache_status"]} == {"fresh"}
    assert await count(session_factory, DeveloperProfile) == 1
    assert await count(session_factory, Repository) == 2
    assert await count(session_factory, ProfileSnapshot) == 2
    assert await count(session_factory, RepositorySnapshot) == 4


async def test_save_retries_once_after_a_concurrent_insert(
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    fake_fetch: FakeFetch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = ProfileRepository.save_snapshot
    attempts: list[int] = []

    async def racing_save(self: ProfileRepository, profile: FetchedProfile) -> Any:
        attempts.append(1)
        if len(attempts) == 1:
            # Another request commits the same developer right after this save
            # looked it up and found nothing: its insert then hits the unique key.
            real_execute = self._session.execute

            async def execute_then_compete(*args: Any, **kwargs: Any) -> Any:
                result = await real_execute(*args, **kwargs)
                self._session.execute = real_execute  # type: ignore[method-assign]
                async with session_factory() as other, other.begin():
                    await original(ProfileRepository(other), profile)
                return result

            self._session.execute = execute_then_compete  # type: ignore[method-assign]
        return await original(self, profile)

    monkeypatch.setattr(ProfileRepository, "save_snapshot", racing_save)

    async with session_factory() as session:
        result = await ProfileService(
            session, fake_fetch, ttl=timedelta(minutes=TTL_MINUTES), clock=clock
        ).get_profile("Octo")

    assert result.profile.username == "Octo"
    assert len(attempts) == 2
    assert await count(session_factory, DeveloperProfile) == 1
    assert await count(session_factory, ProfileSnapshot) == 2


async def test_save_gives_up_after_the_retry(
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    fake_fetch: FakeFetch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def always_conflicts(self: ProfileRepository, profile: FetchedProfile) -> Any:
        raise IntegrityError("INSERT", {}, Exception("unique"))

    monkeypatch.setattr(ProfileRepository, "save_snapshot", always_conflicts)

    async with session_factory() as session:
        service = ProfileService(
            session, fake_fetch, ttl=timedelta(minutes=TTL_MINUTES), clock=clock
        )
        with pytest.raises(IntegrityError):
            await service.get_profile("Octo")

    assert await count(session_factory, ProfileSnapshot) == 0


# --- database failures ------------------------------------------------------------

DB_SECRET_URL = "postgresql://neondb_owner:npg_SECRETPASSWORD@ep-test.neon.tech/neondb"


def _operational_error() -> OperationalError:
    return OperationalError(
        "SELECT profile_snapshots.id FROM profile_snapshots WHERE github_username = $1",
        {"github_username": "octo"},
        ConnectionError(f"could not connect to {DB_SECRET_URL}"),
    )


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (_operational_error(), 503, "database_unavailable"),
        (
            ConnectionRefusedError(f"connect to {DB_SECRET_URL} refused"),
            503,
            "database_unavailable",
        ),
        (TimeoutError("connect timeout"), 503, "database_unavailable"),
        (
            ProgrammingError("SELECT broken FROM nowhere", {}, Exception("relation missing")),
            500,
            "database_error",
        ),
    ],
    ids=["operational", "socket_refused", "connect_timeout", "other_sqlalchemy"],
)
async def test_database_failure_on_read_returns_a_sanitized_error(
    error: Exception,
    status: int,
    code: str,
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def failing_read(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(ProfileRepository, "get_latest_snapshot", failing_read)

    with caplog.at_level(logging.DEBUG):
        response = await get(client, "Octo")

    assert response.status_code == status
    assert response.json()["code"] == code
    assert set(response.json()) == {"detail", "code"}
    for leak in ("npg_SECRETPASSWORD", "neondb_owner", "ep-test.neon.tech", "SELECT", "Traceback"):
        assert leak not in response.text
        assert leak not in caplog.text
    assert fake_fetch.calls == []  # failed before GitHub was called


async def test_database_failure_on_save_returns_500_and_keeps_nothing(
    client: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def always_conflicts(self: ProfileRepository, profile: FetchedProfile) -> Any:
        raise IntegrityError("INSERT INTO developer_profiles ...", {}, Exception("unique"))

    monkeypatch.setattr(ProfileRepository, "save_snapshot", always_conflicts)

    response = await get(client, "Octo")

    assert response.status_code == 500
    assert response.json() == {"detail": "A database error occurred.", "code": "database_error"}
    assert "INSERT" not in response.text
    assert await count(session_factory, ProfileSnapshot) == 0


# --- fetch rate limit --------------------------------------------------------


async def test_cache_hits_are_not_counted_against_the_fetch_limit(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter
) -> None:
    limiter.set(per_client=1)

    responses = [await get(client, "Octo") for _ in range(5)]

    assert [r.json()["cache_status"] for r in responses] == ["fresh"] + ["cached"] * 4
    assert len(fake_fetch.calls) == 1


async def test_over_the_limit_without_a_snapshot_returns_429_with_retry_after(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter
) -> None:
    limiter.set(per_client=1)
    assert (await get(client, "Octo")).status_code == 200
    limiter.now = 600.0  # ten minutes into the one-hour window

    response = await get(client, "someone-else")

    assert response.status_code == 429
    assert response.json() == {
        "detail": "Too many profile refreshes. Try again later.",
        "code": "profile_fetch_rate_limited",
    }
    assert response.headers["retry-after"] == "3000"
    assert len(fake_fetch.calls) == 1  # GitHub was not called


async def test_refresh_over_the_limit_serves_the_stored_snapshot_as_stale(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter, clock: Clock
) -> None:
    limiter.set(per_client=1)
    first = (await get(client, "Octo")).json()
    clock.advance(minutes=1)

    response = await get(client, "Octo", refresh="true")

    assert response.status_code == 200
    assert response.json()["cache_status"] == "stale"
    assert response.json()["fetched_at"] == first["fetched_at"]
    assert len(fake_fetch.calls) == 1


async def test_expired_cache_over_the_limit_serves_stale(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter, clock: Clock
) -> None:
    limiter.set(per_client=1)
    await get(client, "Octo")
    clock.advance(minutes=TTL_MINUTES + 1)

    response = await get(client, "Octo")

    assert response.json()["cache_status"] == "stale"
    assert len(fake_fetch.calls) == 1


async def test_the_limit_frees_up_after_the_window(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter
) -> None:
    limiter.set(per_client=1)
    await get(client, "Octo")
    limiter.now = 3600.0

    response = await get(client, "Octo", refresh="true")

    assert response.json()["cache_status"] == "fresh"
    assert len(fake_fetch.calls) == 2


async def test_clients_have_separate_budgets_under_a_shared_global_limit(
    client: httpx.AsyncClient, fake_fetch: FakeFetch, limiter: Limiter
) -> None:
    limiter.set(per_client=1, global_limit=2)

    async def from_ip(ip: str) -> httpx.Response:
        transport = ASGITransport(app=app, client=(ip, 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            return await get(http, "Octo", refresh="true")

    assert (await from_ip("10.0.0.1")).json()["cache_status"] == "fresh"
    assert (await from_ip("10.0.0.1")).json()["cache_status"] == "stale"  # per-client limit
    assert (await from_ip("10.0.0.2")).json()["cache_status"] == "fresh"  # own budget
    assert (await from_ip("10.0.0.3")).json()["cache_status"] == "stale"  # global limit
    assert len(fake_fetch.calls) == 2
