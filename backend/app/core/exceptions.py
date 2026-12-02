"""Domain exceptions for external API clients and configuration."""


class DevReadyError(Exception):
    """Base exception for DevReady domain errors."""


class ConfigurationError(DevReadyError):
    """Raised when required application configuration or credentials are missing."""


class ExternalAPIError(DevReadyError):
    """Raised when an upstream external API returns an error or invalid response."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class APIAuthenticationError(ExternalAPIError):
    """Raised when external API authentication fails (e.g., invalid or expired token)."""


class APIRateLimitError(ExternalAPIError):
    """Raised when an external API rate limit is exceeded."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = 429,
        reset_at: int | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message, provider=provider, status_code=status_code)
        self.reset_at = reset_at
        self.retry_after = retry_after


class APINotFoundError(ExternalAPIError):
    """Raised when a requested resource does not exist on the external API."""


class APITimeoutError(ExternalAPIError):
    """Raised when an external API request exceeds the configured timeout."""


class InvalidResponseError(ExternalAPIError):
    """Raised when an external API returns malformed or unexpected payload data."""
