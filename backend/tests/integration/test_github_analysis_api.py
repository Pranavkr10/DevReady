"""POST /api/v1/analyses/github: username in, ranked stored jobs out.

Reuses the profile API fixtures: a migrated SQLite database, a fake GitHub
fetch, a fixed clock and an unlimited fetch limiter.
"""

# Fixtures imported from test_profiles_api are pytest parameters, not redefinitions.
# ruff: noqa: F811

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import APINotFoundError, APITimeoutError
from app.models.analysis import AnalysisRun
from app.models.job import JobPosting
from app.schemas.analyses import GitHubAnalysisResponse
from tests.integration.test_profiles_api import (  # noqa: F401  (fixtures)
    T0,
    FakeFetch,
    Limiter,
    client,
    clock,
    count,
    fake_fetch,
    limiter,
    make_profile,
    make_repo,
    session_factory,
)


async def add_job(
    factory: async_sessionmaker[AsyncSession],
    title: str,
    *,
    required: list[str],
    preferred: list[str] | None = None,
    remote: bool = False,
    location: str | None = "Berlin",
    expired: bool = False,
) -> None:
    async with factory() as session, session.begin():
        session.add(
            JobPosting(
                id=uuid.uuid4(),
                external_id=f"ext-{uuid.uuid4().hex[:8]}",
                content_hash=uuid.uuid4().hex,
                source="test",
                title=title,
                company="Acme",
                location=location,
                is_remote=remote,
                description_raw=f"{title} using {', '.join(required)}",
                description_clean=f"{title} using {', '.join(required)}",
                url="https://jobs.example/1",
                required_skills=required,
                preferred_skills=preferred or [],
                first_seen_at=T0 - timedelta(days=1),
                last_seen_at=T0,
                expires_at=T0 + timedelta(days=30),
                is_expired=expired,
            )
        )


def body(username: str = "Octo", **overrides: Any) -> dict[str, Any]:
    return {
        "username": username,
        "target_role": "Backend Engineer",
        "include_issues_and_prs": False,
        "filters": {"published_after": "2026-11-08"},
        **overrides,
    }


async def analyze(http: httpx.AsyncClient, **kwargs: Any) -> httpx.Response:
    return await http.post("/api/v1/analyses/github", json=body(**kwargs))


async def test_analysis_fetches_the_profile_and_ranks_stored_jobs(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_job(session_factory, "FastAPI Engineer", required=["FastAPI", "Python"])
    await add_job(session_factory, "Go Engineer", required=["Go", "Kubernetes"])
    await add_job(session_factory, "Old Job", required=["Python"], expired=True)

    response = await analyze(client)

    assert response.status_code == 200
    data = response.json()
    GitHubAnalysisResponse.model_validate(data)
    assert data["meta"]["cache_status"] == "fresh"
    assert data["meta"]["target_role"] == "Backend Engineer"
    assert data["meta"]["jobs_excluded"] == 0
    assert data["meta"]["ignored_filters"] == ["published_after"]
    assert data["match"]["username"] == "Octo"
    assert data["match"]["total_jobs_evaluated"] == 2  # the expired job isn't scored
    top = data["match"]["matches"][0]
    assert top["title"] == "FastAPI Engineer"
    assert {"FastAPI", "Python"} <= set(top["matched_skills"])
    assert data["readiness"] == {"status": "scored", "score": round(top["match_score"], 1)}
    assert fake_fetch.calls == [("Octo", False)]
    assert await count(session_factory, AnalysisRun) == 0  # nothing persisted


async def test_second_analysis_uses_the_cached_profile(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_job(session_factory, "FastAPI Engineer", required=["FastAPI"])
    await analyze(client)

    response = await analyze(client, username="octo")

    assert response.json()["meta"]["cache_status"] == "cached"
    assert len(fake_fetch.calls) == 1


async def test_include_issues_is_passed_to_the_fetch(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    await analyze(client, include_issues_and_prs=True)

    assert fake_fetch.calls == [("Octo", True)]


async def test_remote_and_location_filters_are_applied_and_counted(
    client: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await add_job(session_factory, "Remote FastAPI", required=["FastAPI"], remote=True)
    await add_job(session_factory, "Berlin FastAPI", required=["FastAPI"])
    await add_job(session_factory, "Pune FastAPI", required=["FastAPI"], location="Pune")

    response = await analyze(client, filters={"is_remote": False, "location": "Berlin"})

    data = response.json()
    assert [m["title"] for m in data["match"]["matches"]] == ["Berlin FastAPI"]
    assert data["meta"]["jobs_excluded"] == 2
    assert data["meta"]["ignored_filters"] == []


async def test_unsupported_filters_are_reported_not_applied(
    client: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await add_job(session_factory, "FastAPI Engineer", required=["FastAPI"])

    response = await analyze(
        client,
        filters={
            "employment_types": ["contract"],
            "salary_min": 90000,
            "published_after": "2026-12-01",
        },
    )

    data = response.json()
    assert data["meta"]["ignored_filters"] == ["employment_types", "salary_min", "published_after"]
    assert data["match"]["total_jobs_evaluated"] == 1


async def test_no_matching_jobs_is_insufficient_evidence(client: httpx.AsyncClient) -> None:
    response = await analyze(client)

    assert response.status_code == 200
    assert response.json()["readiness"] == {
        "status": "insufficient_evidence",
        "score": None,
        "reason": "No stored jobs match these filters.",
        "threshold": "At least one repository with a detectable skill, and one matching job.",
    }


async def test_profile_without_skills_is_insufficient_evidence(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_job(session_factory, "FastAPI Engineer", required=["FastAPI"])
    fake_fetch.profile_kwargs = {"repos": ()}

    response = await analyze(client)

    readiness = response.json()["readiness"]
    assert readiness["status"] == "insufficient_evidence"
    assert readiness["reason"] == "0 repositories analyzed, no detectable skills."


async def test_unknown_user_returns_the_profile_error(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    fake_fetch.outcomes.append(APINotFoundError("gone", provider="GitHub", status_code=404))

    response = await analyze(client, username="ghost")

    assert response.status_code == 404
    assert response.json()["code"] == "github_user_not_found"


async def test_github_timeout_falls_back_to_a_stored_profile(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    clock: Any,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_job(session_factory, "FastAPI Engineer", required=["FastAPI"])
    await analyze(client)
    clock.advance(minutes=60)
    fake_fetch.outcomes.append(APITimeoutError("timed out", provider="GitHub"))

    response = await analyze(client)

    assert response.status_code == 200
    assert response.json()["meta"]["cache_status"] == "stale"


async def test_fetch_limit_without_a_snapshot_returns_429(
    client: httpx.AsyncClient, limiter: Limiter
) -> None:
    limiter.set(per_client=1)
    await analyze(client)

    response = await analyze(client, username="someone-else")

    assert response.status_code == 429
    assert response.json()["code"] == "profile_fetch_rate_limited"
    assert "retry-after" in response.headers


async def test_invalid_request_is_rejected(
    client: httpx.AsyncClient, fake_fetch: FakeFetch
) -> None:
    bad_username = await analyze(client, username="-bad")
    no_role = await client.post(
        "/api/v1/analyses/github", json={"username": "Octo", "target_role": ""}
    )
    bad_filter = await analyze(client, filters={"employment_types": ["gig"]})

    assert bad_username.status_code == 422
    assert bad_username.json()["code"] == "invalid_username"
    assert no_role.status_code == 422
    assert bad_filter.status_code == 422
    assert fake_fetch.calls == []


async def test_match_profile_repositories_reach_the_matcher(
    client: httpx.AsyncClient,
    fake_fetch: FakeFetch,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await add_job(session_factory, "Django Engineer", required=["Django"])
    repo = make_repo("site", 9)
    fake_fetch.outcomes.append(
        make_profile(repos=(replace(repo, requirements_txt="django==5.0\n", readme=None),))
    )

    response = await analyze(client)

    top = response.json()["match"]["matches"][0]
    assert top["matched_skills"] == ["Django"]
    assert "Django" in response.json()["match"]["demonstrated_skills"]
