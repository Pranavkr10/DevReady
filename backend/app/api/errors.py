"""Consistent API error responses: ``{"detail": "<message>", "code": "<code>"}``.

``detail`` stays a plain string, so clients that only read ``detail`` (the
frontend's ``describeApiError``) keep working. Messages are fixed text: upstream
error messages, URLs and credentials never reach a response or a log line.
"""

from __future__ import annotations

import logging
import math
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DisconnectionError, InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ConfigurationError,
    ExternalAPIError,
)
from app.services.github_profile_fetcher import GitHubProfileIncompleteError
from app.services.rate_limit import ProfileFetchRateLimited

logger = logging.getLogger(__name__)


class APIError(Exception):
    """An error with a stable machine-readable code and a safe message."""

    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.headers = headers


async def api_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, APIError)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code},
        headers=exc.headers,
    )


def github_profile_error(
    exc: Exception, *, username: str, now: float | None = None
) -> APIError | None:
    """Map a profile fetch failure to an ``APIError``; ``None`` if it isn't one.

    ``now`` is a Unix timestamp, used to turn ``X-RateLimit-Reset`` into
    ``Retry-After``.
    """
    if isinstance(exc, ProfileFetchRateLimited):
        return APIError(
            429,
            "profile_fetch_rate_limited",
            "Too many profile refreshes. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        )
    # Subclasses before ExternalAPIError.
    if isinstance(exc, APINotFoundError):
        return APIError(404, "github_user_not_found", f"GitHub user '{username}' was not found.")
    if isinstance(exc, APIRateLimitError):
        retry_after = _retry_after_seconds(exc, now=time.time() if now is None else now)
        return APIError(
            429,
            "github_rate_limited",
            "GitHub's rate limit was reached. Try again later.",
            headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
        )
    if isinstance(exc, APIAuthenticationError | ConfigurationError):
        _log(exc)
        return APIError(
            503,
            "github_unavailable",
            "GitHub access isn't configured correctly on the server.",
        )
    if isinstance(exc, APITimeoutError):
        return APIError(504, "github_timeout", "GitHub took too long to respond. Try again.")
    if isinstance(exc, GitHubProfileIncompleteError):
        _log(exc)
        return APIError(
            502,
            "github_profile_incomplete",
            "Too many repositories couldn't be fetched from GitHub. Try again later.",
        )
    if isinstance(exc, ExternalAPIError):
        _log(exc)
        return APIError(502, "github_upstream_error", "GitHub returned an error. Try again later.")
    return None


def database_error(exc: Exception) -> APIError | None:
    """Map a database failure to an ``APIError``; ``None`` if it isn't one.

    Connection-level failures (server unreachable, connection dropped, pool
    exhausted, a driver socket error or connect timeout) are 503: retrying later
    can succeed. Any other SQLAlchemy error is 500. Neither response nor log
    carries the SQL, its parameters or the connection URL.

    Raw ``OSError``/``TimeoutError`` count as database errors only because, on
    the profile route, GitHub transport errors are already wrapped in
    ``ExternalAPIError`` by ``BaseAsyncAPIClient``; the database driver is the
    only other source.
    """
    if isinstance(
        exc, OperationalError | InterfaceError | DisconnectionError | PoolTimeoutError | OSError
    ):
        _log_database(exc)
        return APIError(
            503,
            "database_unavailable",
            "The database is temporarily unavailable. Try again shortly.",
            headers={"Retry-After": "5"},
        )
    if isinstance(exc, SQLAlchemyError):
        _log_database(exc)
        return APIError(500, "database_error", "A database error occurred.")
    return None


def _retry_after_seconds(exc: APIRateLimitError, *, now: float) -> int | None:
    if exc.retry_after is not None and exc.retry_after >= 0:
        return exc.retry_after
    if exc.reset_at is not None:
        return max(math.ceil(exc.reset_at - now), 1)
    return None


def _log(exc: Exception) -> None:
    # Type and status only: the message can carry upstream text.
    logger.warning(
        "GitHub profile fetch failed: %s (status=%s).",
        type(exc).__name__,
        getattr(exc, "status_code", None),
    )


def _log_database(exc: Exception) -> None:
    # Type and SQLAlchemy error code only: the message can carry SQL and the host.
    logger.error(
        "Database error on the profile endpoint: %s (code=%s).",
        type(exc).__name__,
        getattr(exc, "code", None),
    )
