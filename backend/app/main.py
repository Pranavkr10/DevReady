"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_skill_taxonomy
from app.api.errors import APIError, api_error_handler
from app.api.v1 import api_v1_router
from app.core.app_logging import configure_logging
from app.core.config import settings
from app.core.database import get_session_factory
from app.core.exceptions import ConfigurationError
from app.services.job_ingestor import JobSyncResult
from app.services.job_scheduler import PeriodicJobSync
from app.services.job_sync import run_job_sync


async def run_scheduled_job_sync() -> JobSyncResult:
    """One locked ingestion run with its own DB session and HTTP client."""
    return await run_job_sync(
        cfg=settings,
        session_factory=get_session_factory(),
        taxonomy=get_skill_taxonomy(),
        max_pages=settings.JOB_SYNC_MAX_PAGES,
        trigger="scheduler",
    )


def check_scheduler_config() -> None:
    """The in-process scheduler must stay off on production web instances."""
    if settings.APP_ENV.strip().lower() == "production" and settings.JOB_SYNC_INTERVAL_MINUTES > 0:
        raise ConfigurationError(
            "JOB_SYNC_INTERVAL_MINUTES must be 0 when APP_ENV=production; "
            "schedule 'python -m app.cli sync' on a cron instance instead."
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    check_scheduler_config()
    scheduler: PeriodicJobSync | None = None
    if settings.JOB_SYNC_INTERVAL_MINUTES > 0:
        scheduler = PeriodicJobSync(
            run_scheduled_job_sync,
            interval_seconds=settings.JOB_SYNC_INTERVAL_MINUTES * 60,
            initial_delay_seconds=settings.JOB_SYNC_INITIAL_DELAY_SECONDS,
        )
        scheduler.start()
    app.state.job_sync_scheduler = scheduler
    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler.stop()


app = FastAPI(
    title="DevReady",
    description="GitHub-powered Developer Readiness Platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

app.add_exception_handler(APIError, api_error_handler)
app.include_router(api_v1_router)


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "application": "DevReady",
    }


@app.get("/")
async def root():
    return {
        "message": "Welcome to DevReady API",
    }
