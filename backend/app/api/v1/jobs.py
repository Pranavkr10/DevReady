"""Job listing and protected synchronization endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_job_client,
    get_skill_taxonomy,
    verify_sync_api_key,
)
from app.clients.job_api_client import JobAPIClient
from app.core.config import settings
from app.core.database import get_db_session
from app.core.exceptions import ExternalAPIError
from app.models.job import JobPosting
from app.repositories.job_repository import JobRepository
from app.schemas.jobs import (
    JobListResponse,
    JobPostingResponse,
    JobSyncRequest,
    JobSyncResponse,
)
from app.services.job_ingestor import JobIngestor
from app.services.taxonomy import SkillTaxonomy

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _to_job_response(row: JobPosting) -> JobPostingResponse:
    return JobPostingResponse(
        id=row.id,
        external_id=row.external_id,
        source=row.source,
        title=row.title,
        company=row.company,
        location=row.location,
        is_remote=row.is_remote,
        employment_types=list(row.employment_types or []),
        description_clean=row.description_clean,
        url=row.url,
        source_url=row.source_url,
        tags=list(row.tags or []),
        required_skills=list(row.required_skills or []),
        preferred_skills=list(row.preferred_skills or []),
        salary_min=row.salary_min,
        salary_max=row.salary_max,
        published_at=row.published_at,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        is_expired=row.is_expired,
    )


@router.get("", response_model=JobListResponse)
async def list_jobs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    include_expired: bool = False,
    keyword: str | None = None,
    location: str | None = None,
    remote: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobListResponse:
    """List persisted job postings from the database (never hits external APIs)."""
    repo = JobRepository(session)
    rows, total = await repo.list_postings(
        include_expired=include_expired,
        keyword=keyword,
        location=location,
        remote=remote,
        limit=limit,
        offset=offset,
    )
    return JobListResponse(
        items=[_to_job_response(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/sync",
    response_model=JobSyncResponse,
    dependencies=[Depends(verify_sync_api_key)],
)
async def sync_jobs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    job_client: Annotated[JobAPIClient, Depends(get_job_client)],
    taxonomy: Annotated[SkillTaxonomy, Depends(get_skill_taxonomy)],
    payload: JobSyncRequest | None = None,
) -> JobSyncResponse:
    """Manually trigger asynchronous job ingestion from Arbeitnow."""
    req = payload or JobSyncRequest()
    ingestor = JobIngestor(
        job_client=job_client,
        session=session,
        taxonomy=taxonomy,
        ttl_days=settings.JOB_EXPIRATION_DAYS,
    )
    try:
        result = await ingestor.sync_jobs(
            max_pages=req.max_pages,
            start_page=req.start_page,
            keyword=req.keyword,
            location=req.location,
            remote=req.remote,
        )
    except ExternalAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"External job sync failed: {exc}",
        ) from exc

    return JobSyncResponse(
        source=result.source,
        pages_fetched=result.pages_fetched,
        fetched_count=result.fetched_count,
        inserted_count=result.inserted_count,
        updated_count=result.updated_count,
        expired_count=result.expired_count,
        duplicate_count=result.duplicate_count,
        partial_failure=result.partial_failure,
        errors=list(result.errors),
    )
