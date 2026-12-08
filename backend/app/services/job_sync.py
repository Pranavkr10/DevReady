"""One locked job sync run, and the structured summary every trigger emits.

``locked_sync`` is the single path for the CLI (``python -m app.cli sync``),
the HTTP endpoint and the opt-in in-process scheduler: it takes the job sync
lock, runs the sync and always logs one JSON summary (logger
``app.sync.summary``), including for skipped and failed runs.

``run_job_sync`` builds its own DB session and HTTP client (CLI, scheduler).
The HTTP endpoint builds its ingestor from request-scoped dependencies and
passes it to ``locked_sync`` directly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, fields
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.job_api_client import ArbeitnowJobClient, JobAPIClient
from app.core.app_logging import SUMMARY_LOGGER
from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.services.job_ingestor import (
    NORMALIZATION_VERSION,
    JobIngestor,
    JobSyncResult,
    Sleeper,
)
from app.services.sync_lock import LockHandle, SyncAlreadyRunning, job_sync_lock
from app.services.taxonomy import SkillTaxonomy

ClientFactory = Callable[[], AbstractAsyncContextManager[JobAPIClient]]
AfterSync = Callable[[LockHandle | None, JobSyncResult], Awaitable[None]]
LockFactory = Callable[[Settings], AbstractAsyncContextManager[Any]]
Trigger = Literal["cli", "http", "scheduler"]

summary_logger = logging.getLogger(SUMMARY_LOGGER)

_RESULT_FIELDS = tuple(f.name for f in fields(JobSyncResult))


async def locked_sync(
    *,
    cfg: Settings,
    trigger: Trigger,
    taxonomy_version: str | None,
    run: Callable[[LockHandle | None], Awaitable[JobSyncResult]],
    lock: LockFactory = job_sync_lock,
) -> JobSyncResult:
    """Hold the job sync lock for the whole of ``run()`` and log one summary.

    ``final_outcome`` in the summary is the result's ``outcome``, or
    ``skipped_lock_held``, ``config_error``, ``cancelled`` or ``error`` when no
    result was produced.

    Raises:
        SyncAlreadyRunning: another sync holds the lock (nothing was fetched).
        ConfigurationError: the lock URL is unusable (see ``sync_lock``).
    """
    started = time.monotonic()
    result: JobSyncResult | None = None
    final_outcome = "error"
    try:
        async with lock(cfg) as handle:
            result = await run(handle)
        final_outcome = result.outcome
        return result
    except SyncAlreadyRunning:
        final_outcome = "skipped_lock_held"
        raise
    except ConfigurationError:
        final_outcome = "config_error"
        raise
    except asyncio.CancelledError:
        final_outcome = "cancelled"
        raise
    finally:
        emit_sync_summary(
            trigger=trigger,
            result=result,
            final_outcome=final_outcome,
            duration_seconds=time.monotonic() - started,
            taxonomy_version=taxonomy_version,
        )


def build_sync_summary(
    *,
    trigger: Trigger,
    result: JobSyncResult | None,
    final_outcome: str,
    duration_seconds: float,
    taxonomy_version: str | None,
) -> dict[str, Any]:
    """The summary as a dict: counts, flags and errors only, never job text.

    Without a result (skipped or failed before the run), counts are 0, flags
    False and ``outcome``/``source`` None.
    """
    if result is not None:
        body = asdict(result)
        body["errors"] = [asdict(e) for e in result.errors]
    else:
        body = dict.fromkeys(_RESULT_FIELDS, 0)
        body.update(
            source=None,
            outcome=None,
            cap_reached=False,
            rate_limited=False,
            truncated=False,
            partial_failure=False,
            lock_lost=False,
            errors=[],
        )
    body.update(
        event="job_sync_summary",
        trigger=trigger,
        final_outcome=final_outcome,
        duration_seconds=round(duration_seconds, 3),
        normalization_version=NORMALIZATION_VERSION,
        taxonomy_version=taxonomy_version,
    )
    return body


def emit_sync_summary(**kwargs: Any) -> dict[str, Any]:
    """Log the summary as one JSON line and return it. Never raises."""
    summary = build_sync_summary(**kwargs)
    try:
        summary_logger.info(json.dumps(summary, sort_keys=True, default=str))
    except Exception:  # pragma: no cover - logging must never break a sync
        logging.getLogger(__name__).warning("Could not log the job sync summary", exc_info=True)
    return summary


async def run_job_sync(
    *,
    cfg: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    taxonomy: SkillTaxonomy,
    max_pages: int,
    start_page: int = 1,
    trigger: Trigger = "cli",
    client_factory: ClientFactory = ArbeitnowJobClient,
    lock: LockFactory = job_sync_lock,
    sleep: Sleeper = asyncio.sleep,
    after_sync: AfterSync | None = None,
) -> JobSyncResult:
    """Take the job sync lock, then run one sync with its own session and client.

    ``after_sync(handle, result)`` runs after the sync's session is closed but
    **inside the same lock hold** (``sync --embed``). It must handle its own
    errors; the sync summary is logged after it returns.

    Raises:
        SyncAlreadyRunning: another sync holds the lock (nothing was fetched).
        ConfigurationError: the lock URL is unusable (see ``sync_lock``).
    """

    async def run(handle: LockHandle | None) -> JobSyncResult:
        async with session_factory() as session, client_factory() as job_client:
            ingestor = JobIngestor(
                job_client=job_client,
                session=session,
                taxonomy=taxonomy,
                ttl_days=cfg.JOB_EXPIRATION_DAYS,
                page_delay_seconds=cfg.JOB_SYNC_PAGE_DELAY_SECONDS,
                sleep=sleep,
            )
            result = await ingestor.sync_jobs(
                max_pages=max_pages, start_page=start_page, lock=handle
            )
        if after_sync is not None:
            await after_sync(handle, result)
        return result

    return await locked_sync(
        cfg=cfg,
        trigger=trigger,
        taxonomy_version=taxonomy.version,
        run=run,
        lock=lock,
    )
