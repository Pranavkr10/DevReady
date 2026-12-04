"""Provider-agnostic job API protocol and Arbeitnow adapter."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable
from urllib.parse import parse_qs, urlparse

import httpx

from app.clients.base import BaseAsyncAPIClient
from app.core.exceptions import (
    APIRateLimitError,
    ExternalAPIError,
    InvalidResponseError,
)

ARBEITNOW_API_URL = "https://www.arbeitnow.com/api/job-board-api"
ARBEITNOW_ATTRIBUTION_URL = "https://www.arbeitnow.com"


@dataclass(frozen=True, slots=True)
class RawJobPosting:
    """Provider-normalized raw job posting returned by job API clients."""

    title: str
    company: str
    description: str
    url: str
    source: str
    published_at: str | None
    salary_min: float | None
    salary_max: float | None
    external_id: str | None = None
    location: str | None = None
    remote: bool | None = None
    tags: list[str] = field(default_factory=list)
    job_types: list[str] = field(default_factory=list)
    source_url: str | None = None


@dataclass(frozen=True, slots=True)
class JobSearchPage:
    """Single paginated response page from a JobAPIClient."""

    items: list[RawJobPosting]
    page: int
    next_page: int | None
    next_url: str | None
    per_page: int | None
    source: str
    attribution_url: str | None = None

    @property
    def has_next(self) -> bool:
        """Whether another upstream page is available."""
        return self.next_url is not None or self.next_page is not None


@runtime_checkable
class JobAPIClient(Protocol):
    """Provider-agnostic interface for job search API clients."""

    async def fetch_page(
        self,
        page: int = 1,
        *,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
    ) -> JobSearchPage:
        """Fetch a single normalized page of job postings."""
        ...


@dataclass(slots=True)
class _CachedPage:
    stored_at: float
    page_data: JobSearchPage


class ArbeitnowJobClient(BaseAsyncAPIClient):
    """Async client for the public Arbeitnow Job Board API.

    Arbeitnow requires no API key, updates roughly hourly, and requires
    attributing/linking back to arbeitnow.com per its API usage terms.
    """

    provider_name = "Arbeitnow"

    def __init__(
        self,
        *,
        base_url: str = ARBEITNOW_API_URL,
        timeout: float = 15.0,
        cache_ttl_seconds: float = 300.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds must be >= 0.")

        headers = {
            "Accept": "application/json",
            "User-Agent": "DevReady-Backend/1.0",
        }
        super().__init__(
            base_url=base_url,
            timeout=timeout,
            default_headers=headers,
            http_client=http_client,
        )
        self._cache_ttl_seconds = cache_ttl_seconds
        self._page_cache: dict[int, _CachedPage] = {}

    def clear_cache(self) -> None:
        """Clear cached upstream API pages."""
        self._page_cache.clear()

    async def fetch_page(
        self,
        page: int = 1,
        *,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
    ) -> JobSearchPage:
        """Fetch one page from Arbeitnow and apply optional client-side filters.

        Pagination remains controlled by the caller. Unfiltered page responses are
        cached in memory up to `cache_ttl_seconds` to respect Arbeitnow fair use.
        """
        if page < 1:
            raise ValueError("page must be >= 1.")

        unfiltered = self._get_cached_page(page)
        if unfiltered is None:
            response = await self._request("GET", self._base_url, params={"page": page})
            self._raise_for_status(response)
            payload = self._decode_json(response)
            unfiltered = self._parse_page(
                payload, requested_page=page, status_code=response.status_code
            )
            self._set_cached_page(page, unfiltered)

        if keyword is None and location is None and remote is None:
            return unfiltered

        filtered_items = self.filter_postings(
            unfiltered.items,
            keyword=keyword,
            location=location,
            remote=remote,
        )
        return JobSearchPage(
            items=filtered_items,
            page=unfiltered.page,
            next_page=unfiltered.next_page,
            next_url=unfiltered.next_url,
            per_page=unfiltered.per_page,
            source=unfiltered.source,
            attribution_url=unfiltered.attribution_url,
        )

    @staticmethod
    def filter_postings(
        postings: list[RawJobPosting],
        *,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
    ) -> list[RawJobPosting]:
        """Apply optional client-side keyword, location, and remote filtering."""
        kw = keyword.strip().lower() if keyword and keyword.strip() else None
        loc = location.strip().lower() if location and location.strip() else None

        filtered: list[RawJobPosting] = []
        for posting in postings:
            if remote is not None and posting.remote is not remote:
                continue
            if loc is not None and loc not in (posting.location or "").lower():
                continue
            if kw is not None:
                searchable = " ".join(
                    [
                        posting.title,
                        posting.company,
                        posting.description,
                        *posting.tags,
                    ]
                ).lower()
                if kw not in searchable:
                    continue
            filtered.append(posting)
        return filtered

    def _get_cached_page(self, page: int) -> JobSearchPage | None:
        if self._cache_ttl_seconds <= 0:
            return None
        cached = self._page_cache.get(page)
        if cached is None:
            return None
        if (time.monotonic() - cached.stored_at) >= self._cache_ttl_seconds:
            self._page_cache.pop(page, None)
            return None
        return cached.page_data

    def _set_cached_page(self, page: int, page_data: JobSearchPage) -> None:
        if self._cache_ttl_seconds > 0:
            self._page_cache[page] = _CachedPage(
                stored_at=time.monotonic(),
                page_data=page_data,
            )

    def _raise_for_status(self, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return

        status = response.status_code
        if status == 429:
            retry_after = self._parse_int_header(response.headers.get("Retry-After"))
            raise APIRateLimitError(
                "Arbeitnow API rate limit exceeded. Respect fair-use limits before retrying.",
                provider=self.provider_name,
                status_code=status,
                retry_after=retry_after,
            )

        raise ExternalAPIError(
            f"Arbeitnow API error (HTTP {status}): {response.reason_phrase or 'Unexpected error'}",
            provider=self.provider_name,
            status_code=status,
        )

    @staticmethod
    def _parse_int_header(value: str | None) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def _parse_page(
        self,
        payload: Any,
        *,
        requested_page: int,
        status_code: int,
    ) -> JobSearchPage:
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise InvalidResponseError(
                "Expected a JSON object containing a 'data' list from Arbeitnow API.",
                provider=self.provider_name,
                status_code=status_code,
            )

        postings = [self._parse_posting(item, status_code) for item in payload["data"]]

        links = payload.get("links")
        next_url: str | None = None
        if isinstance(links, dict):
            raw_next = links.get("next")
            if isinstance(raw_next, str) and raw_next.strip():
                next_url = raw_next.strip()

        next_page = (
            self._extract_page_number(next_url, fallback=requested_page + 1) if next_url else None
        )

        meta = payload.get("meta")
        per_page: int | None = None
        if isinstance(meta, dict) and isinstance(meta.get("per_page"), int):
            per_page = meta["per_page"]

        return JobSearchPage(
            items=postings,
            page=requested_page,
            next_page=next_page,
            next_url=next_url,
            per_page=per_page,
            source="arbeitnow",
            attribution_url=ARBEITNOW_ATTRIBUTION_URL,
        )

    def _parse_posting(self, item: Any, status_code: int) -> RawJobPosting:
        if not isinstance(item, dict):
            raise InvalidResponseError(
                "Expected each Arbeitnow job entry to be a JSON object.",
                provider=self.provider_name,
                status_code=status_code,
            )

        company = str(item.get("company_name") or "").strip() or "Unknown"
        title = str(item.get("title") or "").strip()
        description = str(item.get("description") or "")
        url = str(item.get("url") or "").strip()
        slug = str(item.get("slug") or "").strip() or None
        location = str(item.get("location") or "").strip() or None
        remote = item.get("remote") if isinstance(item.get("remote"), bool) else None

        tags = [str(tag) for tag in (item.get("tags") or []) if isinstance(tag, str)]
        job_types = [
            str(job_type) for job_type in (item.get("job_types") or []) if isinstance(job_type, str)
        ]

        return RawJobPosting(
            title=title,
            company=company,
            description=description,
            url=url,
            source="arbeitnow",
            published_at=self._parse_timestamp(item.get("created_at")),
            # Arbeitnow does not provide structured salary data; never fabricate values.
            salary_min=None,
            salary_max=None,
            external_id=slug,
            location=location,
            remote=remote,
            tags=tags,
            job_types=job_types,
            source_url=ARBEITNOW_ATTRIBUTION_URL,
        )

    @staticmethod
    def _parse_timestamp(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, tz=UTC).isoformat()
        if isinstance(value, str) and value.strip():
            raw = value.strip()
            if raw.isdigit():
                return datetime.fromtimestamp(int(raw), tz=UTC).isoformat()
            return raw
        return None

    @staticmethod
    def _extract_page_number(next_url: str, *, fallback: int) -> int:
        query = parse_qs(urlparse(next_url).query)
        page_values = query.get("page")
        if page_values and page_values[0].isdigit():
            return int(page_values[0])
        return fallback
