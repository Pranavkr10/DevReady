"""Centralized application configuration loaded from environment variables."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import ConfigurationError

_BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """12-factor settings for DevReady."""

    GITHUB_TOKEN: str | None = None
    APP_ENV: str = "development"
    DEBUG: bool = True

    # Runtime connection (Neon: the pooled "-pooler" URL). Stored as SecretStr so
    # printing or logging the settings never reveals credentials.
    DATABASE_URL: SecretStr = SecretStr("sqlite+aiosqlite:///./devready.db")
    # Direct (unpooled) URL (Neon: the direct URL). Read from DATABASE_URL_UNPOOLED,
    # else DATABASE_MIGRATION_URL; the first alias present wins. Falls back to
    # DATABASE_URL when neither is set (see migration_database_url).
    DATABASE_MIGRATION_URL: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("DATABASE_URL_UNPOOLED", "DATABASE_MIGRATION_URL"),
    )
    DATABASE_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DATABASE_MAX_OVERFLOW: int = Field(default=5, ge=0, le=50)
    DATABASE_POOL_RECYCLE_SECONDS: int = Field(default=300, ge=1)
    DATABASE_CONNECT_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    DATABASE_ECHO: bool = False

    JOB_SYNC_API_KEY: str | None = None
    JOB_EXPIRATION_DAYS: int = 30
    # In-process scheduled ingestion. 0 disables it; keep it off on web
    # instances. Full syncs run through the CLI on a cron instance
    # (`python -m app.cli sync`). With APP_ENV=production any other value fails
    # startup.
    JOB_SYNC_INTERVAL_MINUTES: int = Field(default=0, ge=0)
    JOB_SYNC_INITIAL_DELAY_SECONDS: int = 30
    # PROVISIONAL, pending the owner's review of docs/arbeitnow-feed.md (days
    # 1-3 observed). These are tuning values, not contracts: override them by
    # environment, and never assert them in tests.
    # Safety cap for a full (CLI/cron) sync. Observed: 28, 29 and 28 pages.
    JOB_SYNC_MAX_PAGES: int = Field(default=35, ge=1, le=200)
    # Spacing between page requests. 15 s is the only spacing observed to
    # finish a full run without an HTTP 429.
    JOB_SYNC_PAGE_DELAY_SECONDS: float = Field(default=15.0, ge=0)
    # Upper limit for the manual POST /api/v1/jobs/sync, which runs inside an
    # HTTP request. Larger requests are rejected with 422. At the 15 s spacing,
    # 3 pages take at least ~31 s of fetching before any database writes.
    JOB_SYNC_MANUAL_MAX_PAGES: int = Field(default=3, ge=1, le=200)
    # While a sync holds the advisory lock, the lock connection checks this often
    # that the lock is still held; a lost lock stops the sync at its next page.
    JOB_SYNC_LOCK_HEARTBEAT_SECONDS: float = Field(default=30.0, ge=1)

    # Text embeddings (Phase 5.4.3b). Tuning values, not contracts: override by
    # environment and never assert them in tests. The model directory holds the
    # pinned files listed in app/services/embeddings/model_manifest.json; it is
    # never downloaded at runtime (scripts/fetch_embedding_model.py fills it).
    EMBEDDING_MODEL_DIR: str = str(_BACKEND_DIR / "models" / "all-MiniLM-L6-v2" / "1110a243fdf4")
    EMBEDDING_BATCH_SIZE: int = Field(default=16, ge=1, le=256)
    # Set per host (<= its vCPUs); 2 until the host is chosen.
    EMBEDDING_INTRA_OP_THREADS: int = Field(default=2, ge=1, le=64)
    EMBEDDING_MAX_CONCURRENCY: int = Field(default=1, ge=1, le=8)
    # Queue timeout: waiting for the inference semaphore (nothing has started).
    EMBEDDING_QUEUE_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    # Inference timeout: a running call is stopped through RunOptions.terminate.
    # 0 turns it off (the CLI passes 0).
    EMBEDDING_INFERENCE_TIMEOUT_SECONDS: float = Field(default=10.0, ge=0)
    EMBEDDING_WARMUP: bool = False
    # embed-jobs: jobs per database transaction, and the most jobs one run embeds
    # (the rest carries over to the next run).
    EMBEDDING_JOB_BATCH_SIZE: int = Field(default=64, ge=1, le=1000)
    EMBEDDING_MAX_JOBS_PER_RUN: int = Field(default=2000, ge=1)

    # GitHub profile fetching and caching.
    PROFILE_CACHE_TTL_MINUTES: int = Field(default=15, ge=0)
    GITHUB_MAX_REPOS: int = Field(default=20, ge=1, le=100)
    GITHUB_FETCH_CONCURRENCY: int = Field(default=5, ge=1, le=20)
    GITHUB_REPO_LIST_MAX_PAGES: int = Field(default=1, ge=1)
    GITHUB_README_MAX_CHARS: int = Field(default=4000, ge=1)
    GITHUB_MANIFEST_MAX_BYTES: int = Field(default=65536, ge=1)
    GITHUB_FETCH_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0)

    # Limits on GitHub profile fetches (cache hits are never counted). One fetch
    # costs about 82 GitHub calls at GITHUB_MAX_REPOS=20, against 5,000 per hour
    # for the token. 0 disables a limit. In-process: reset on restart.
    PROFILE_FETCH_LIMIT_PER_CLIENT: int = Field(default=10, ge=0)
    PROFILE_FETCH_LIMIT_GLOBAL: int = Field(default=40, ge=0)
    PROFILE_FETCH_LIMIT_WINDOW_SECONDS: int = Field(default=3600, ge=1)

    # Analysis persistence.
    ANALYSIS_STORED_MATCHES: int = Field(default=50, ge=1, le=200)

    MATCH_WEIGHT_OVERLAP: float = 0.65
    MATCH_WEIGHT_RECENCY: float = 0.20
    MATCH_WEIGHT_TFIDF: float = 0.15

    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def migration_database_url(self) -> str:
        """Direct URL: DATABASE_URL_UNPOOLED, else DATABASE_MIGRATION_URL, else DATABASE_URL."""
        url = self.DATABASE_MIGRATION_URL or self.DATABASE_URL
        return url.get_secret_value()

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
