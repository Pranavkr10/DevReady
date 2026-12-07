"""Integration tests for Arbeitnow job ingestion, DB persistence, and FastAPI routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_job_client
from app.clients.job_api_client import JobSearchPage, RawJobPosting
from app.core.config import settings
from app.core.database import Base, get_db_session
from app.core.exceptions import ExternalAPIError
from app.main import app
from app.models.job import JobPosting
from app.repositories.job_repository import JobRepository
from app.services.job_ingestor import JobIngestor, normalize_raw_job
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy


class FakeJobClient:
    """In-memory fake JobAPIClient for deterministic ingestion tests."""

    def __init__(self, pages: dict[int, JobSearchPage | Exception]) -> None:
        self._pages = pages
        self.calls: list[int] = []

    async def fetch_page(
        self,
        page: int = 1,
        *,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
    ) -> JobSearchPage:
        self.calls.append(page)
        outcome = self._pages[page]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
async def async_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as session:
        yield session

    await engine.dispose()


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def test_job_normalization_and_skill_classification(taxonomy: SkillTaxonomy) -> None:
    raw = RawJobPosting(
        title="  Senior   Python Engineer ",
        company="",
        description=(
            "<p>Build scalable APIs with Python, FastAPI, and PostgreSQL.</p>"
            "<p>Nice to have:</p>"
            "<ul><li>Docker and Kubernetes</li></ul>"
        ),
        url="https://www.arbeitnow.com/jobs/py-eng-1",
        source="arbeitnow",
        published_at="2026-11-28T10:00:00+00:00",
        salary_min=None,
        salary_max=None,
        external_id="py-eng-1",
        location="  Berlin  ",
        remote=True,
        tags=["python"],
        job_types=["full time", "Full-Time", "contract"],
        source_url="https://www.arbeitnow.com",
    )

    norm = normalize_raw_job(raw, taxonomy)

    assert norm.title == "Senior Python Engineer"
    assert norm.company == "Unknown"
    assert norm.location == "Berlin"
    assert norm.is_remote is True
    assert norm.employment_types == ["Full-time", "Contract"]
    assert "<p>" not in norm.description_clean
    assert norm.required_skills == ["FastAPI", "PostgreSQL", "Python"]
    assert norm.preferred_skills == ["Docker", "Kubernetes"]


@pytest.mark.asyncio
async def test_ingestion_deduplication_and_repeated_runs(
    async_session: AsyncSession,
    taxonomy: SkillTaxonomy,
) -> None:
    posting_v1 = RawJobPosting(
        title="Backend Dev",
        company="Acme",
        description="<p>Python and FastAPI</p>",
        url="https://www.arbeitnow.com/jobs/acme-1",
        source="arbeitnow",
        published_at="2026-11-20T00:00:00+00:00",
        salary_min=None,
        salary_max=None,
        external_id="acme-1",
        location="Berlin",
        remote=True,
        tags=["python"],
        job_types=["Full-time"],
        source_url="https://www.arbeitnow.com",
    )
    # Duplicate external_id within the same page should deduplicate cleanly
    client_run1 = FakeJobClient(
        {
            1: JobSearchPage(
                items=[posting_v1, posting_v1],
                page=1,
                next_page=None,
                next_url=None,
                per_page=300,
                source="arbeitnow",
            )
        }
    )

    t1 = datetime(2026, 11, 25, 12, 0, 0, tzinfo=UTC)
    ingestor1 = JobIngestor(
        job_client=client_run1,
        session=async_session,
        taxonomy=taxonomy,
        ttl_days=14,
    )
    res1 = await ingestor1.sync_jobs(max_pages=2, now=t1)

    assert res1.inserted == 1
    assert res1.refreshed == 0
    # The same external_id twice on one page is written once.
    assert (res1.raw_items_fetched, res1.unique_jobs, res1.duplicates_skipped) == (2, 1, 1)
    assert res1.partial_failure is False

    # Second run updates existing row without overwriting first_seen_at
    posting_v2 = RawJobPosting(
        title="Senior Backend Dev",
        company="Acme",
        description="<p>Python, FastAPI, and PostgreSQL</p>",
        url="https://www.arbeitnow.com/jobs/acme-1",
        source="arbeitnow",
        published_at="2026-11-20T00:00:00+00:00",
        salary_min=None,
        salary_max=None,
        external_id="acme-1",
        location="Berlin",
        remote=True,
        tags=["python"],
        job_types=["Full-time"],
        source_url="https://www.arbeitnow.com",
    )
    client_run2 = FakeJobClient(
        {
            1: JobSearchPage(
                items=[posting_v2],
                page=1,
                next_page=None,
                next_url=None,
                per_page=300,
                source="arbeitnow",
            )
        }
    )
    t2 = t1 + timedelta(days=2)
    ingestor2 = JobIngestor(
        job_client=client_run2,
        session=async_session,
        taxonomy=taxonomy,
        ttl_days=14,
    )
    res2 = await ingestor2.sync_jobs(max_pages=2, now=t2)

    assert res2.inserted == 0
    assert res2.refreshed == 1
    assert res2.content_changed == 1

    rows = list((await async_session.execute(select(JobPosting))).scalars())
    assert len(rows) == 1
    row = rows[0]
    assert row.title == "Senior Backend Dev"
    assert row.first_seen_at.replace(tzinfo=UTC) == t1
    assert row.last_seen_at.replace(tzinfo=UTC) == t2
    assert row.expires_at.replace(tzinfo=UTC) == t2 + timedelta(days=14)
    assert row.is_expired is False


def _raw(external_id: str, *, description: str, title: str = "Backend Dev") -> RawJobPosting:
    return RawJobPosting(
        title=title,
        company="Acme",
        description=description,
        url=f"https://www.arbeitnow.com/jobs/{external_id}",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id=external_id,
        location="Berlin",
    )


def _single_page(*items: RawJobPosting) -> FakeJobClient:
    return FakeJobClient(
        {
            1: JobSearchPage(
                items=list(items),
                page=1,
                next_page=None,
                next_url=None,
                per_page=300,
                source="arbeitnow",
            )
        }
    )


@pytest.mark.asyncio
async def test_reposted_jobs_are_merged_by_content_hash(
    async_session: AsyncSession,
    taxonomy: SkillTaxonomy,
) -> None:
    t1 = datetime(2026, 11, 1, tzinfo=UTC)
    original = _raw("acme-1", description="<p>Python and FastAPI</p>")
    res1 = await JobIngestor(
        job_client=_single_page(original), session=async_session, taxonomy=taxonomy
    ).sync_jobs(max_pages=1, now=t1)
    assert (res1.inserted, res1.reposts_merged) == (1, 0)

    # Same listing re-posted under a new id (cosmetic whitespace/case change),
    # plus a second copy of it in the same batch.
    t2 = t1 + timedelta(days=3)
    repost = _raw("acme-1-repost", description="<p>python   and FastAPI</p>")
    repost_copy = _raw("acme-1-copy", description="<p>Python and FastAPI</p>")
    res2 = await JobIngestor(
        job_client=_single_page(repost, repost_copy), session=async_session, taxonomy=taxonomy
    ).sync_jobs(max_pages=1, now=t2)

    assert res2.inserted == 0
    assert res2.reposts_merged == 2

    rows = list((await async_session.execute(select(JobPosting))).scalars())
    assert len(rows) == 1
    row = rows[0]
    assert row.external_id == "acme-1"  # original identity preserved
    assert row.first_seen_at.replace(tzinfo=UTC) == t1
    assert row.last_seen_at.replace(tzinfo=UTC) == t2  # refreshed by the re-post
    assert row.url.endswith("acme-1-repost") or row.url.endswith("acme-1-copy")


@pytest.mark.asyncio
async def test_empty_descriptions_are_not_merged_by_content_hash(
    async_session: AsyncSession,
    taxonomy: SkillTaxonomy,
) -> None:
    res = await JobIngestor(
        job_client=_single_page(
            _raw("blank-1", description="", title="Software Engineer"),
            _raw("blank-2", description="", title="Software Engineer"),
        ),
        session=async_session,
        taxonomy=taxonomy,
    ).sync_jobs(max_pages=1, now=datetime(2026, 11, 1, tzinfo=UTC))

    assert res.inserted == 2
    assert res.reposts_merged == 0


@pytest.mark.asyncio
async def test_partial_and_total_api_failures_handled_safely(
    async_session: AsyncSession,
    taxonomy: SkillTaxonomy,
) -> None:
    # Total failure on page 1 is reported in the result and leaves the DB untouched
    failing_client = FakeJobClient(
        {1: ExternalAPIError("Upstream down", provider="Arbeitnow", status_code=503)}
    )
    ingestor_fail = JobIngestor(
        job_client=failing_client,
        session=async_session,
        taxonomy=taxonomy,
    )
    failed = await ingestor_fail.sync_jobs(max_pages=2, now=datetime(2026, 12, 1, tzinfo=UTC))
    assert failed.outcome == "partial_failure"
    assert failed.pages_fetched == 0
    assert [(e.page, e.type) for e in failed.errors] == [(1, "ExternalAPIError")]

    assert list((await async_session.execute(select(JobPosting))).scalars()) == []

    # Partial failure: page 1 succeeds and commits, page 2 fails safely
    p1_job = RawJobPosting(
        title="Data Engineer",
        company="DataCo",
        description="Python and SQL",
        url="https://www.arbeitnow.com/jobs/data-1",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id="data-1",
    )
    partial_client = FakeJobClient(
        {
            1: JobSearchPage(
                items=[p1_job],
                page=1,
                next_page=2,
                next_url="https://www.arbeitnow.com/api/job-board-api?page=2",
                per_page=300,
                source="arbeitnow",
            ),
            2: ExternalAPIError("Bad gateway", provider="Arbeitnow", status_code=502),
        }
    )
    ingestor_partial = JobIngestor(
        job_client=partial_client,
        session=async_session,
        taxonomy=taxonomy,
    )
    res = await ingestor_partial.sync_jobs(max_pages=2, now=datetime(2026, 12, 1, tzinfo=UTC))

    assert res.pages_fetched == 1
    assert res.inserted == 1
    assert res.partial_failure is True
    assert res.truncated is True
    assert [(e.page, e.type) for e in res.errors] == [(2, "ExternalAPIError")]
    assert len(list((await async_session.execute(select(JobPosting))).scalars())) == 1


@pytest.mark.asyncio
async def test_expired_postings_marked_not_deleted(
    async_session: AsyncSession,
    taxonomy: SkillTaxonomy,
) -> None:
    posting = RawJobPosting(
        title="Old Role",
        company="LegacyCorp",
        description="",
        url="https://www.arbeitnow.com/jobs/old-1",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id="old-1",
    )
    client = FakeJobClient(
        {
            1: JobSearchPage(
                items=[posting],
                page=1,
                next_page=None,
                next_url=None,
                per_page=300,
                source="arbeitnow",
            )
        }
    )
    t_start = datetime(2026, 11, 1, tzinfo=UTC)
    ingestor = JobIngestor(
        job_client=client,
        session=async_session,
        taxonomy=taxonomy,
        ttl_days=5,
    )
    await ingestor.sync_jobs(max_pages=1, now=t_start)

    repo = JobRepository(async_session)
    expired_count = await repo.mark_expired_postings(now=t_start + timedelta(days=6))
    await async_session.commit()

    assert expired_count == 1
    active_rows, active_total = await repo.list_postings(include_expired=False)
    all_rows, all_total = await repo.list_postings(include_expired=True)
    assert active_total == 0
    assert active_rows == []
    assert all_total == 1
    assert all_rows[0].is_expired is True


@pytest.mark.asyncio
async def test_fastapi_endpoints_sync_list_and_match_without_external_calls_on_match(
    async_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_jobs = FakeJobClient(
        {
            1: JobSearchPage(
                items=[
                    RawJobPosting(
                        title="FastAPI Backend Engineer",
                        company="DevCorp",
                        description="<p>Python, FastAPI, PostgreSQL.</p><p>Preferred: Docker</p>",
                        url="https://www.arbeitnow.com/jobs/fastapi-1",
                        source="arbeitnow",
                        published_at="2026-11-30T00:00:00+00:00",
                        salary_min=None,
                        salary_max=None,
                        external_id="fastapi-1",
                        location="Remote",
                        remote=True,
                        tags=["python", "fastapi"],
                        job_types=["Full-time"],
                        source_url="https://www.arbeitnow.com",
                    ),
                    RawJobPosting(
                        title="Empty Description Role",
                        company="BlankCo",
                        description="",
                        url="https://www.arbeitnow.com/jobs/empty-1",
                        source="arbeitnow",
                        published_at=None,
                        salary_min=None,
                        salary_max=None,
                        external_id="empty-1",
                    ),
                ],
                page=1,
                next_page=None,
                next_url=None,
                per_page=300,
                source="arbeitnow",
            )
        }
    )

    async def override_db():
        yield async_session

    async def override_job_client():
        yield fake_jobs

    monkeypatch.setattr(settings, "JOB_SYNC_API_KEY", "test-secret-key")
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_job_client] = override_job_client

    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Existing health endpoint remains intact
            health_resp = await client.get("/health")
            assert health_resp.status_code == 200
            assert health_resp.json()["status"] == "healthy"

            # Unauthenticated sync must be rejected
            unauth_resp = await client.post("/api/v1/jobs/sync")
            assert unauth_resp.status_code == 401

            # Authorized sync persists jobs
            sync_resp = await client.post(
                "/api/v1/jobs/sync",
                headers={"X-Sync-Token": "test-secret-key"},
                json={"max_pages": 1},
            )
            assert sync_resp.status_code == 200
            sync_data = sync_resp.json()
            assert sync_data["inserted"] == 2
            assert sync_data["outcome"] == "feed_end_reached"
            assert len(fake_jobs.calls) == 1

            # List jobs from DB
            list_resp = await client.get("/api/v1/jobs", params={"remote": True})
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1

            # Match endpoint must NOT call external JobAPIClient
            calls_before_match = len(fake_jobs.calls)
            match_resp = await client.post(
                "/api/v1/analyses/match",
                json={
                    "username": "octodev",
                    "repositories": [
                        {
                            "name": "api-repo",
                            "pushed_at": "2026-11-30T00:00:00Z",
                            "primary_language": "Python",
                            "languages": {"Python": 15000},
                            "readme": "FastAPI service with PostgreSQL",
                            "requirements_txt": "fastapi==0.115.0\n",
                            "latest_commit_at": datetime.now(UTC).isoformat(),
                        }
                    ],
                },
            )
            assert match_resp.status_code == 200
            assert len(fake_jobs.calls) == calls_before_match

            match_data = match_resp.json()
            assert match_data["total_jobs_evaluated"] == 2
            top_match = match_data["matches"][0]
            assert top_match["title"] == "FastAPI Backend Engineer"
            assert top_match["match_score"] > 50.0
            assert set(top_match["matched_skills"]) == {"FastAPI", "PostgreSQL", "Python"}
            assert top_match["missing_preferred_skills"] == ["Docker"]
            assert "FastAPI" in top_match["evidence"]
            # Every score component is exposed so the UI can explain the match.
            for component in ("overlap_score", "jaccard", "recency_bonus", "tfidf_similarity"):
                assert 0.0 <= top_match[component] <= 1.0
            # All required skills proven, preferred Docker missing:
            # (3 * 1.0) / (3 * 1.0 + 1 * 0.5) = 0.8571
            assert top_match["overlap_score"] == pytest.approx(0.8571, abs=1e-4)
            assert top_match["recency_bonus"] == pytest.approx(1.0)

            # Empty GitHub profile handled cleanly without errors
            empty_match_resp = await client.post(
                "/api/v1/analyses/match",
                json={"username": "empty-dev", "repositories": []},
            )
            assert empty_match_resp.status_code == 200
            assert empty_match_resp.json()["matches"][0]["match_score"] == 0.0
    finally:
        app.dependency_overrides.clear()
