"""Unit tests for the Arbeitnow JobAPIClient adapter."""

from __future__ import annotations

import json

import httpx
import pytest

from app.clients.job_api_client import (
    ARBEITNOW_ATTRIBUTION_URL,
    ArbeitnowJobClient,
    JobAPIClient,
)
from app.core.exceptions import (
    APIRateLimitError,
    APITimeoutError,
    ExternalAPIError,
    InvalidResponseError,
)


def _make_mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_arbeitnow_client_implements_protocol() -> None:
    async with _make_mock_client(lambda req: httpx.Response(200, json={"data": []})) as http:
        client = ArbeitnowJobClient(http_client=http)
        assert isinstance(client, JobAPIClient)


@pytest.mark.asyncio
async def test_fetch_page_normalizes_response_and_pagination() -> None:
    payload = {
        "data": [
            {
                "slug": "senior-python-engineer-123",
                "company_name": "Acme Tech",
                "title": "Senior Python Engineer",
                "description": "<p>Build FastAPI services. Competitive pay $120k.</p>",
                "remote": True,
                "url": "https://www.arbeitnow.com/jobs/senior-python-engineer-123",
                "tags": ["python", "fastapi"],
                "job_types": ["Full-time"],
                "location": "Berlin, Germany",
                "created_at": 1700000000,
            }
        ],
        "links": {
            "next": "https://www.arbeitnow.com/api/job-board-api?page=2",
        },
        "meta": {
            "per_page": 300,
        },
    }

    async with _make_mock_client(
        lambda req: httpx.Response(200, json=payload)
    ) as http:
        client = ArbeitnowJobClient(http_client=http)
        page = await client.fetch_page(page=1)

    assert page.page == 1
    assert page.next_page == 2
    assert page.next_url == "https://www.arbeitnow.com/api/job-board-api?page=2"
    assert page.has_next is True
    assert page.per_page == 300
    assert page.source == "arbeitnow"
    assert page.attribution_url == ARBEITNOW_ATTRIBUTION_URL

    assert len(page.items) == 1
    job = page.items[0]
    assert job.title == "Senior Python Engineer"
    assert job.company == "Acme Tech"
    assert job.description == "<p>Build FastAPI services. Competitive pay $120k.</p>"
    assert job.url == "https://www.arbeitnow.com/jobs/senior-python-engineer-123"
    assert job.source == "arbeitnow"
    assert job.source_url == ARBEITNOW_ATTRIBUTION_URL
    assert job.external_id == "senior-python-engineer-123"
    assert job.location == "Berlin, Germany"
    assert job.remote is True
    assert job.tags == ["python", "fastapi"]
    assert job.job_types == ["Full-time"]
    assert job.published_at == "2023-11-14T22:13:20+00:00"
    # Salary must never be invented from description text
    assert job.salary_min is None
    assert job.salary_max is None


@pytest.mark.asyncio
async def test_fetch_page_handles_last_page_and_missing_company() -> None:
    payload = {
        "data": [
            {
                "slug": "anon-role-1",
                "company_name": "",
                "title": "Backend Developer",
                "description": "Work on APIs.",
                "remote": False,
                "url": "https://www.arbeitnow.com/jobs/anon-role-1",
                "tags": [],
                "job_types": [],
                "location": "",
                "created_at": None,
            }
        ],
        "links": {"next": None},
        "meta": {},
    }

    async with _make_mock_client(
        lambda req: httpx.Response(200, json=payload)
    ) as http:
        client = ArbeitnowJobClient(http_client=http)
        page = await client.fetch_page(page=3)

    assert page.has_next is False
    assert page.next_page is None
    assert page.next_url is None
    assert len(page.items) == 1
    job = page.items[0]
    assert job.company == "Unknown"
    assert job.location is None
    assert job.published_at is None
    assert job.salary_min is None
    assert job.salary_max is None


@pytest.mark.asyncio
async def test_client_side_filtering_and_page_caching() -> None:
    call_count = 0
    payload = {
        "data": [
            {
                "slug": "python-berlin",
                "company_name": "PyCo",
                "title": "Python Backend Developer",
                "description": "FastAPI and PostgreSQL",
                "remote": True,
                "url": "https://www.arbeitnow.com/jobs/python-berlin",
                "tags": ["python", "backend"],
                "job_types": ["Full-time"],
                "location": "Berlin",
                "created_at": 1700000000,
            },
            {
                "slug": "java-munich",
                "company_name": "JavaCo",
                "title": "Java Engineer",
                "description": "Spring Boot microservices",
                "remote": False,
                "url": "https://www.arbeitnow.com/jobs/java-munich",
                "tags": ["java"],
                "job_types": ["Full-time"],
                "location": "Munich",
                "created_at": 1700000100,
            },
        ],
        "links": {"next": "https://www.arbeitnow.com/api/job-board-api?page=2"},
        "meta": {"per_page": 300},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.url.params["page"] == "1"
        return httpx.Response(200, json=payload)

    async with _make_mock_client(handler) as http:
        client = ArbeitnowJobClient(http_client=http, cache_ttl_seconds=300.0)

        python_remote = await client.fetch_page(
            page=1, keyword="python", location="berlin", remote=True
        )
        # Second call with different filters should hit cache instead of HTTP
        java_onsite = await client.fetch_page(
            page=1, keyword="java", location="munich", remote=False
        )

    assert call_count == 1
    assert [job.external_id for job in python_remote.items] == ["python-berlin"]
    assert python_remote.has_next is True
    assert [job.external_id for job in java_onsite.items] == ["java-munich"]

    # Clearing cache forces a new request
    client.clear_cache()
    async with _make_mock_client(handler) as http2:
        client2 = ArbeitnowJobClient(http_client=http2, cache_ttl_seconds=0)
        await client2.fetch_page(page=1)
        await client2.fetch_page(page=1)
    assert call_count == 3


@pytest.mark.asyncio
async def test_rate_limit_raises_api_rate_limit_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "60"},
            json={"message": "Too Many Requests"},
        )

    async with _make_mock_client(handler) as http:
        client = ArbeitnowJobClient(http_client=http)
        with pytest.raises(APIRateLimitError) as exc_info:
            await client.fetch_page(page=1)

    assert exc_info.value.provider == "Arbeitnow"
    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 60


@pytest.mark.asyncio
async def test_server_error_and_invalid_json_raise_domain_errors() -> None:
    async with _make_mock_client(
        lambda req: httpx.Response(503, text="Service Unavailable")
    ) as http:
        client = ArbeitnowJobClient(http_client=http)
        with pytest.raises(ExternalAPIError) as exc_info:
            await client.fetch_page(page=1)
    assert exc_info.value.status_code == 503

    async with _make_mock_client(
        lambda req: httpx.Response(200, content=b"not-json")
    ) as http:
        client = ArbeitnowJobClient(http_client=http)
        with pytest.raises(InvalidResponseError):
            await client.fetch_page(page=1)

    async with _make_mock_client(
        lambda req: httpx.Response(200, text=json.dumps({"data": "not-a-list"}))
    ) as http:
        client = ArbeitnowJobClient(http_client=http)
        with pytest.raises(InvalidResponseError):
            await client.fetch_page(page=1)


@pytest.mark.asyncio
async def test_timeout_raises_api_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=request)

    async with _make_mock_client(handler) as http:
        client = ArbeitnowJobClient(http_client=http, timeout=1.0)
        with pytest.raises(APITimeoutError) as exc_info:
            await client.fetch_page(page=1)

    assert exc_info.value.provider == "Arbeitnow"


@pytest.mark.asyncio
async def test_invalid_arguments_raise_value_error() -> None:
    with pytest.raises(ValueError):
        ArbeitnowJobClient(cache_ttl_seconds=-1)

    async with _make_mock_client(lambda req: httpx.Response(200, json={"data": []})) as http:
        client = ArbeitnowJobClient(http_client=http)
        with pytest.raises(ValueError):
            await client.fetch_page(page=0)


@pytest.mark.asyncio
async def test_request_with_headers_none_and_client_ownership() -> None:
    """Regression test: headers=None works with both injected and owned clients."""
    captured_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers)
        return httpx.Response(200, json={"data": []})

    # 1. Externally injected client: defaults are sent and client remains open after aclose()
    async with _make_mock_client(handler) as injected_http:
        client = ArbeitnowJobClient(http_client=injected_http)
        await client._request("GET", "/test", headers=None)
        await client.aclose()
        assert injected_http.is_closed is False

    assert captured_headers[0]["accept"] == "application/json"
    assert captured_headers[0]["user-agent"] == "DevReady-Backend/1.0"

    # 2. Internally owned client: headers=None works and client closes on context exit
    owned_client = ArbeitnowJobClient()
    owned_client._client = httpx.AsyncClient(
        base_url=owned_client._base_url,
        headers=owned_client._default_headers,
        transport=httpx.MockTransport(handler),
    )
    async with owned_client:
        await owned_client._request("GET", "/test", headers=None)
    assert owned_client._client.is_closed is True
    assert captured_headers[1]["accept"] == "application/json"
