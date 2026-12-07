"""API tests: sync ingests the complete feed; filtering happens on GET /api/v1/jobs."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_job_client
from app.clients.job_api_client import JobSearchPage, RawJobPosting
from app.core.config import settings
from app.core.database import Base, get_db_session
from app.main import app
from app.repositories.job_repository import location_terms

SYNC_HEADERS = {"X-Sync-Token": "test-secret-key"}


def _raw(external_id: str, *, title: str, location: str | None, remote: bool) -> RawJobPosting:
    return RawJobPosting(
        title=title,
        company="Acme",
        description=f"<p>{title} using Python and FastAPI.</p>",
        url=f"https://www.arbeitnow.com/jobs/{external_id}",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id=external_id,
        location=location,
        remote=remote,
        tags=[],
        job_types=[],
    )


FEED = [
    _raw("berlin", title="Backend Engineer", location="Berlin", remote=False),
    _raw("munich", title="Data Engineer", location="München, Bayern, Deutschland", remote=False),
    _raw("de", title="Platform Engineer", location="Hamburg, Germany", remote=False),
    _raw("zurich", title="ML Engineer", location="Zürich, Schweiz", remote=False),
    _raw("nl", title="Python Developer", location="Netherlands (Remote)", remote=False),
    _raw("flag", title="Python Developer", location="Paris", remote=True),
    _raw("hybrid", title="Analyst (Hybrid)", location="Amsterdam", remote=True),
]


class SpyJobClient:
    """Records exactly what the ingestor asks the provider for."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def fetch_page(self, page: int = 1, **kwargs) -> JobSearchPage:
        self.calls.append({"page": page, **kwargs})
        return JobSearchPage(
            items=list(FEED),
            page=page,
            next_page=None,
            next_url=None,
            per_page=100,
            source="arbeitnow",
        )


@pytest.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[httpx.AsyncClient, SpyJobClient]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    spy = SpyJobClient()

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    async def override_job_client() -> AsyncIterator[SpyJobClient]:
        yield spy

    monkeypatch.setattr(settings, "JOB_SYNC_API_KEY", "test-secret-key")
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_job_client] = override_job_client
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as http:
            yield http, spy
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_job_client, None)
        await engine.dispose()


# --- sync contract -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "removed_field",
    [{"keyword": "string"}, {"location": "string"}, {"remote": True}],
)
async def test_sync_rejects_removed_filter_fields(
    client: tuple[httpx.AsyncClient, SpyJobClient], removed_field: dict
) -> None:
    http, spy = client
    resp = await http.post(
        "/api/v1/jobs/sync", headers=SYNC_HEADERS, json={"max_pages": 1, **removed_field}
    )
    assert resp.status_code == 422
    assert next(iter(removed_field)) in resp.text
    assert spy.calls == []  # nothing was fetched or stored


@pytest.mark.asyncio
async def test_sync_ingests_the_complete_feed_without_filters(
    client: tuple[httpx.AsyncClient, SpyJobClient],
) -> None:
    http, spy = client
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS, json={"max_pages": 1})
    assert resp.status_code == 200
    assert resp.json()["inserted"] == len(FEED)
    # The provider is asked for a page only; no keyword/location/remote.
    assert spy.calls == [{"page": 1}]

    # Body-less sync still works with defaults.
    assert (await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)).status_code == 200


# --- read filters ------------------------------------------------------------


async def _sync(http: httpx.AsyncClient) -> None:
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS, json={"max_pages": 1})
    assert resp.status_code == 200


async def _external_ids(http: httpx.AsyncClient, **params) -> set[str]:
    resp = await http.get("/api/v1/jobs", params={"limit": 100, **params})
    assert resp.status_code == 200
    return {item["external_id"] for item in resp.json()["items"]}


@pytest.mark.asyncio
async def test_remote_filter_uses_inferred_remote_flag(
    client: tuple[httpx.AsyncClient, SpyJobClient],
) -> None:
    http, _ = client
    await _sync(http)
    # "Netherlands (Remote)" inferred remote; provider flag kept; hybrid wins over flag.
    assert await _external_ids(http, remote="true") == {"nl", "flag"}
    assert "hybrid" in await _external_ids(http, remote="false")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Germany", {"munich", "de"}),
        ("Deutschland", {"munich", "de"}),
        ("germany", {"munich", "de"}),
        ("Switzerland", {"zurich"}),
        ("Schweiz", {"zurich"}),
        ("Berlin", {"berlin"}),
        ("Netherlands", {"nl"}),
    ],
)
async def test_location_filter_understands_country_synonyms(
    client: tuple[httpx.AsyncClient, SpyJobClient], query: str, expected: set[str]
) -> None:
    http, _ = client
    await _sync(http)
    assert await _external_ids(http, location=query) == expected


@pytest.mark.asyncio
async def test_keyword_filter_on_reads(client: tuple[httpx.AsyncClient, SpyJobClient]) -> None:
    http, _ = client
    await _sync(http)
    assert await _external_ids(http, keyword="Python Developer") == {"nl", "flag"}
    assert await _external_ids(http, keyword="FastAPI") == {job.external_id for job in FEED}


def test_location_terms() -> None:
    assert location_terms("Germany") == ["Germany", "deutschland"]
    assert location_terms("  deutschland ") == ["deutschland", "germany"]
    assert location_terms("Österreich") == ["Österreich", "austria", "oesterreich"]
    assert location_terms("Berlin") == ["Berlin"]
