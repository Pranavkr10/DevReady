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
from app.core.exceptions import ConfigurationError
from app.models.job import JobPosting
from app.repositories.job_repository import JobRepository
from app.schemas.jobs import (
    JobListResponse,
    JobPostingResponse,
    JobSyncRequest,
    JobSyncResponse,
    SyncErrorResponse,
)
from app.services.job_ingestor import JobIngestor, JobSyncResult, SyncError
from app.services.job_sync import locked_sync
from app.services.sync_lock import SyncAlreadyRunning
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
    responses={
        409: {"description": "Another job sync is running (job_sync_in_progress)."},
        502: {
            "description": (
                "The first page could not be fetched: no jobs were written (expiry still ran)."
            )
        },
    },
)
async def sync_jobs(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    job_client: Annotated[JobAPIClient, Depends(get_job_client)],
    taxonomy: Annotated[SkillTaxonomy, Depends(get_skill_taxonomy)],
    payload: JobSyncRequest | None = None,
) -> JobSyncResponse:
    """Run a short manual sync of the Arbeitnow feed (no filtering at ingestion).

    Limited to ``JOB_SYNC_MANUAL_MAX_PAGES`` pages because it runs inside the
    request; full syncs use ``python -m app.cli sync``. Takes the same lock as
    the CLI: 409 while another sync runs. If the first page cannot be fetched
    (429 included), the response is 502 as before. Failures after the first
    page are reported in the body (``partial_failure``, ``rate_limited``,
    ``errors``) with 200, because the pages already written are kept.
    """
    req = payload or JobSyncRequest()
    manual_limit = settings.JOB_SYNC_MANUAL_MAX_PAGES
    max_pages = req.max_pages if req.max_pages is not None else manual_limit
    if max_pages > manual_limit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"max_pages must be <= {manual_limit} for the HTTP endpoint; "
                "run 'python -m app.cli sync' for a full sync."
            ),
        )

    ingestor = JobIngestor(
        job_client=job_client,
        session=session,
        taxonomy=taxonomy,
        ttl_days=settings.JOB_EXPIRATION_DAYS,
        page_delay_seconds=settings.JOB_SYNC_PAGE_DELAY_SECONDS,
    )
    try:
        result = await locked_sync(
            cfg=settings,
            trigger="http",
            taxonomy_version=taxonomy.version,
            run=lambda handle: ingestor.sync_jobs(
                max_pages=max_pages, start_page=req.start_page, lock=handle
            ),
        )
    except SyncAlreadyRunning as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="job_sync_in_progress",
        ) from exc
    except ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    first_page_error = _first_page_fetch_error(result)
    if first_page_error is not None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"External job sync failed: {first_page_error.message}",
        )
    return to_sync_response(result)


def _first_page_fetch_error(result: JobSyncResult) -> SyncError | None:
    """The fetch error that stopped the run before any page arrived, if any.

    A lost sync lock is not an upstream failure, so it never makes a 502.
    """
    if result.pages_fetched > 0:
        return None
    return next((e for e in result.errors if e.page is not None and e.type != "LockLost"), None)


def to_sync_response(result: JobSyncResult) -> JobSyncResponse:
    """Serialize a JobSyncResult for the API (also used by the CLI)."""
    return JobSyncResponse(
        source=result.source,
        outcome=result.outcome,
        pages_fetched=result.pages_fetched,
        raw_items_fetched=result.raw_items_fetched,
        unique_jobs=result.unique_jobs,
        duplicates_skipped=result.duplicates_skipped,
        inserted=result.inserted,
        refreshed=result.refreshed,
        content_changed=result.content_changed,
        reposts_merged=result.reposts_merged,
        expired=result.expired,
        cap_reached=result.cap_reached,
        rate_limited=result.rate_limited,
        truncated=result.truncated,
        partial_failure=result.partial_failure,
        lock_lost=result.lock_lost,
        errors=[
            SyncErrorResponse(page=e.page, type=e.type, message=e.message) for e in result.errors
        ],
    )
