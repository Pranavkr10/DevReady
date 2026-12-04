"""Shared async HTTP client utilities for external API adapters."""

from __future__ import annotations

from types import TracebackType
from typing import Any, Self
from urllib.parse import urljoin

import httpx

from app.core.exceptions import (
    APITimeoutError,
    ExternalAPIError,
    InvalidResponseError,
)


class BaseAsyncAPIClient:
    """Reusable async HTTP client wrapper with DI support and safe error handling."""

    provider_name: str = "external"

    def __init__(
        self,
        *,
        base_url: str,
        timeout: float = 15.0,
        default_headers: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._default_headers = dict(default_headers or {})
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            headers=self._default_headers,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client only if this instance created it."""
        if self._owns_client:
            await self._client.aclose()

    def _build_url(self, path_or_url: str) -> str:
        """Resolve a relative endpoint path or full pagination URL safely."""
        if path_or_url.startswith(("http://", "https://")):
            return path_or_url
        return urljoin(f"{self._base_url}/", path_or_url.lstrip("/"))

    def _merge_headers(self, headers: dict[str, str] | None) -> dict[str, str] | None:
        """Merge per-request headers with defaults safely when headers is None."""
        if not self._owns_client:
            merged = {**self._default_headers, **(headers or {})}
            return merged or None
        if headers:
            return {**self._default_headers, **headers}
        return None

    async def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Execute an HTTP request and translate transport failures cleanly."""
        url = self._build_url(path_or_url)
        merged_headers = self._merge_headers(headers)
        try:
            return await self._client.request(
                method=method,
                url=url,
                params=params,
                headers=merged_headers,
                timeout=self._timeout,
            )
        except httpx.TimeoutException as exc:
            raise APITimeoutError(
                f"{self.provider_name} API request timed out after {self._timeout}s.",
                provider=self.provider_name,
            ) from exc
        except httpx.RequestError as exc:
            raise ExternalAPIError(
                f"{self.provider_name} API network error: {exc.__class__.__name__}.",
                provider=self.provider_name,
            ) from exc

    def _decode_json(self, response: httpx.Response) -> Any:
        """Parse a JSON response body or raise InvalidResponseError."""
        try:
            return response.json()
        except ValueError as exc:
            raise InvalidResponseError(
                f"{self.provider_name} API returned invalid JSON (HTTP {response.status_code}).",
                provider=self.provider_name,
                status_code=response.status_code,
            ) from exc
