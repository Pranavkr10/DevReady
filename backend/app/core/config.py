"""Centralized application configuration loaded from environment variables."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import ConfigurationError


class Settings(BaseSettings):
    """12-factor settings for DevReady."""

    GITHUB_TOKEN: str | None = None
    APP_ENV: str = "development"
    DEBUG: bool = True

    DATABASE_URL: str = "sqlite+aiosqlite:///./devready.db"
    JOB_SYNC_API_KEY: str | None = None
    JOB_EXPIRATION_DAYS: int = 30
    # In-process scheduled ingestion. 0 disables it (use POST /api/v1/jobs/sync
    # from an external scheduler instead, e.g. a Render Cron Job).
    JOB_SYNC_INTERVAL_MINUTES: int = 0
    JOB_SYNC_INITIAL_DELAY_SECONDS: int = 30
    JOB_SYNC_MAX_PAGES: int = 3

    # GitHub profile fetching and caching.
    PROFILE_CACHE_TTL_MINUTES: int = Field(default=15, ge=0)
    GITHUB_MAX_REPOS: int = Field(default=20, ge=1, le=100)
    GITHUB_FETCH_CONCURRENCY: int = Field(default=5, ge=1, le=20)
    GITHUB_REPO_LIST_MAX_PAGES: int = Field(default=1, ge=1)
    GITHUB_README_MAX_CHARS: int = Field(default=4000, ge=1)
    GITHUB_MANIFEST_MAX_BYTES: int = Field(default=65536, ge=1)
    GITHUB_FETCH_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0)

    MATCH_WEIGHT_OVERLAP: float = 0.65
    MATCH_WEIGHT_RECENCY: float = 0.20
    MATCH_WEIGHT_TFIDF: float = 0.15

    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def require_github_token(self) -> str:
        """Return configured GITHUB_TOKEN or raise a clear ConfigurationError."""
        token = (self.GITHUB_TOKEN or "").strip()
        if not token:
            raise ConfigurationError(
                "GITHUB_TOKEN is not configured. Set it in backend/.env or environment variables."
            )
        return token

    def require_job_sync_api_key(self) -> str:
        """Return configured JOB_SYNC_API_KEY or raise ConfigurationError."""
        key = (self.JOB_SYNC_API_KEY or "").strip()
        if not key:
            raise ConfigurationError(
                "JOB_SYNC_API_KEY is not configured. Set it to enable protected job sync."
            )
        return key


settings = Settings()
