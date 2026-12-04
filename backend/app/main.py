"""FastAPI application entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_skill_taxonomy
from app.api.v1 import api_v1_router
from app.clients.job_api_client import ArbeitnowJobClient
from app.core.config import settings
from app.core.database import get_session_factory
from app.services.job_ingestor import JobIngestor, JobSyncResult
from app.services.job_scheduler import PeriodicJobSync


async def run_scheduled_job_sync() -> JobSyncResult:
    """One ingestion run with its own DB session and HTTP client."""
    session_factory = get_session_factory()
    async with session_factory() as session, ArbeitnowJobClient() as job_client:
        ingestor = JobIngestor(
            job_client=job_client,
            session=session,
            taxonomy=get_skill_taxonomy(),
            ttl_days=settings.JOB_EXPIRATION_DAYS,
        )
        return await ingestor.sync_jobs(max_pages=settings.JOB_SYNC_MAX_PAGES)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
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
