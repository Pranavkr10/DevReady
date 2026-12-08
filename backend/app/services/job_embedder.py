"""``embed-jobs``: embed eligible jobs into ``job_embeddings`` (plan section 8).

One run:

1. Load the embedder (``EmbeddingUnavailable`` -> configuration error, nothing
   written) and derive ``embedding_version`` from it.
2. Select up to ``max_jobs`` jobs needing embedding: eligible, and no row for
   this version or a different ``input_hash``. Newest first.
3. Per batch of ``job_batch_size`` jobs:
   - check the lock (lost -> stop, ``lock_lost``);
   - cut each job's input text into windows, in a worker thread so the event
     loop (and the lock heartbeat) keeps running; any ``Exception`` while
     windowing one job fails that job alone, which stays eligible;
   - compute **all** vectors of the batch outside any transaction;
   - check the lock again, then write the batch in **one transaction**.
   If the batch's inference fails, its jobs are retried one by one; each job
   that succeeds is written in its own transaction, the others fail and write
   nothing. A database error rolls back that write and stops the run.
4. Committed batches stay committed. Failed or unreached jobs have no current
   row, so the next run selects them again (resumable, no skip list).

Logs and the summary carry job IDs, counts and exception class names only:
never job text, window text, vectors or exception messages.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, TypeVar

import anyio
import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.app_logging import SUMMARY_LOGGER
from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.models.embedding import vector_to_bytes
from app.repositories.embedding_repository import (
    EmbeddingCandidate,
    EmbeddingRecord,
    EmbeddingRepository,
)
from app.services.embedding_text import aggregate_windows, window_text
from app.services.embeddings.base import TextEmbedder
from app.services.embeddings.errors import (
    EmbeddingBusy,
    EmbeddingInferenceError,
    EmbeddingTimeout,
    WindowingError,
)
from app.services.embeddings.service import EmbeddingService
from app.services.embeddings.version import build_embedding_version
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.sync_lock import SyncAlreadyRunning, job_sync_lock

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from app.services.sync_lock import LockHandle

logger = logging.getLogger(__name__)
summary_logger = logging.getLogger(SUMMARY_LOGGER)

EmbedOutcome = Literal["completed", "partial_failure"]
EmbedStep = Literal["windowing", "inference", "write", "lock"]
Trigger = Literal["cli", "sync"]
EmbedderProvider = Callable[[], TextEmbedder]
LockFactory = Callable[[Settings], AbstractAsyncContextManager[Any]]

T = TypeVar("T")

FAILED_IDS_IN_SUMMARY = 20
# Inference failures that isolate the batch job by job (anything else propagates).
_INFERENCE_FAILURES = (EmbeddingInferenceError, EmbeddingTimeout, EmbeddingBusy)


@dataclass(frozen=True, slots=True)
class EmbedError:
    """One recorded failure. ``job_id`` is None for run-level failures."""

    step: EmbedStep
    type: str
    job_id: str | None = None


@dataclass(frozen=True, slots=True)
class EmbedJobsResult:
    outcome: EmbedOutcome
    embedding_version: str
    selected: int
    embedded: int
    failed: int
    up_to_date: int
    """Eligible jobs found already embedded **among those scanned**. When the
    per-run cap is reached the scan stops early, so this is then a lower bound,
    not the total; ``more_pending`` says that more jobs still need embedding."""
    more_pending: bool
    """More jobs needed embedding than the per-run cap; the next run continues."""
    windows: int
    truncated_jobs: int
    window_count_p50: float | None
    window_count_p95: float | None
    window_count_max: int | None
    lock_lost: bool
    partial_failure: bool
    failed_job_ids: tuple[str, ...] = field(default_factory=tuple)
    """At most ``FAILED_IDS_IN_SUMMARY`` IDs; ``failed`` has the total."""
    errors: tuple[EmbedError, ...] = field(default_factory=tuple)


def embedding_version_for(embedder: TextEmbedder) -> str:
    """The version for this embedder: the production pipeline with its revision and backend."""
    return build_embedding_version(revision=embedder.revision, backend=embedder.backend)


@dataclass
class _Prepared:
    candidate: EmbeddingCandidate
    windows: tuple[str, ...]
    token_count: int
    windows_truncated: bool


class JobEmbedder:
    """One ``embed-jobs`` run over an open session (see module docstring)."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        embedder: TextEmbedder,
        service: EmbeddingService,
        taxonomy_version: str,
        normalization_version: int = NORMALIZATION_VERSION,
        job_batch_size: int = 64,
        max_jobs: int = 2000,
    ) -> None:
        if job_batch_size < 1:
            raise ValueError("job_batch_size must be >= 1")
        if max_jobs < 1:
            raise ValueError("max_jobs must be >= 1")
        self._session = session
        self._repo = EmbeddingRepository(session)
        self._embedder = embedder
        self._service = service
        self._taxonomy_version = taxonomy_version
        self._normalization_version = normalization_version
        self._batch_size = job_batch_size
        self._max_jobs = max_jobs
        self.embedding_version = embedding_version_for(embedder)

    async def run(
        self, *, lock: LockHandle | None = None, now: datetime | None = None
    ) -> EmbedJobsResult:
        now = now or datetime.now(UTC)
        async with self._transaction():
            selection = await self._repo.select_candidates(
                embedding_version=self.embedding_version,
                normalization_version=self._normalization_version,
                taxonomy_version=self._taxonomy_version,
                limit=self._max_jobs,
            )

        errors: list[EmbedError] = []
        failed_ids: list[str] = []
        window_counts: list[int] = []
        embedded = truncated = 0
        lock_lost = False
        stop_run = False

        def fail(candidate: EmbeddingCandidate, step: EmbedStep, exc: BaseException) -> None:
            job_id = str(candidate.job_id)
            failed_ids.append(job_id)
            errors.append(EmbedError(step=step, type=type(exc).__name__, job_id=job_id))
            logger.warning(
                "Job embedding failed at %s: job %s (%s)",
                step,
                job_id,
                type(exc).__name__,
                extra={"event": "job_embed_failure", "step": step, "job_id": job_id},
            )

        def lock_is_lost() -> bool:
            nonlocal lock_lost
            if lock is not None and lock.lost and not lock_lost:
                lock_lost = True
                errors.append(EmbedError(step="lock", type=f"LockLost:{lock.lost_reason}"))
                logger.warning(
                    "Job embedding stopped: the sync lock was lost (%s)",
                    lock.lost_reason,
                    extra={"event": "job_embed_lock_lost", "reason": lock.lost_reason},
                )
            return lock_lost

        def committed(prepared: Sequence[_Prepared]) -> None:
            nonlocal embedded, truncated
            embedded += len(prepared)
            truncated += sum(1 for p in prepared if p.windows_truncated)
            window_counts.extend(len(p.windows) for p in prepared)

        for start in range(0, len(selection.candidates), self._batch_size):
            if stop_run or lock_is_lost():
                break
            batch = selection.candidates[start : start + self._batch_size]
            # CPU-bound tokenization runs in one worker thread per batch, in order.
            # A cancellation waits for that thread (see _run_in_thread), so the lock
            # is never released while windowing still runs.
            outcomes = await _run_in_thread(self._prepare_batch, batch)
            prepared: list[_Prepared] = []
            for candidate, outcome in outcomes:
                if isinstance(outcome, Exception):
                    fail(candidate, "windowing", outcome)
                else:
                    prepared.append(outcome)
            if not prepared:
                continue

            try:
                records = await self._embed(prepared)
            except _INFERENCE_FAILURES as exc:
                logger.warning(
                    "Job embedding batch failed (%s); retrying its %d jobs one by one",
                    type(exc).__name__,
                    len(prepared),
                    extra={"event": "job_embed_batch_retry"},
                )
                for item in prepared:
                    if lock_is_lost():
                        stop_run = True
                        break
                    try:
                        [record] = await self._embed([item])
                    except _INFERENCE_FAILURES as single_exc:
                        fail(item.candidate, "inference", single_exc)
                        continue
                    if lock_is_lost():
                        stop_run = True
                        break
                    if not await self._write([record], [item], now, errors):
                        stop_run = True
                        break
                    committed([item])
                continue

            if lock_is_lost():  # check point before the write
                break
            if not await self._write(records, prepared, now, errors):
                break
            committed(prepared)

        failed = len(failed_ids)
        partial = bool(errors)
        return EmbedJobsResult(
            outcome="partial_failure" if partial else "completed",
            embedding_version=self.embedding_version,
            selected=len(selection.candidates),
            embedded=embedded,
            failed=failed,
            up_to_date=selection.up_to_date,
            more_pending=selection.more_pending,
            windows=sum(window_counts),
            truncated_jobs=truncated,
            window_count_p50=_percentile(window_counts, 50),
            window_count_p95=_percentile(window_counts, 95),
            window_count_max=max(window_counts) if window_counts else None,
            lock_lost=lock_lost,
            partial_failure=partial,
            failed_job_ids=tuple(failed_ids[:FAILED_IDS_IN_SUMMARY]),
            errors=tuple(errors),
        )

    # --- steps ---------------------------------------------------------------------

    def _prepare_batch(
        self, batch: Sequence[EmbeddingCandidate]
    ) -> list[tuple[EmbeddingCandidate, _Prepared | Exception]]:
        """Window every job of a batch (worker thread). Any ``Exception`` from one
        job is returned for that job, so the others still proceed; cancellation
        and other ``BaseException``s are never caught."""
        outcomes: list[tuple[EmbeddingCandidate, _Prepared | Exception]] = []
        for candidate in batch:
            try:
                outcomes.append((candidate, self._prepare(candidate)))
            except Exception as exc:
                outcomes.append((candidate, exc))
        return outcomes

    def _prepare(self, candidate: EmbeddingCandidate) -> _Prepared:
        windowed = window_text(candidate.input_text, self._embedder)
        if not windowed.windows:
            raise WindowingError("the job's input text produced no windows")
        return _Prepared(
            candidate=candidate,
            windows=windowed.windows,
            token_count=windowed.token_count,
            windows_truncated=windowed.windows_truncated,
        )

    async def _embed(self, prepared: Sequence[_Prepared]) -> list[EmbeddingRecord]:
        """All vectors of ``prepared`` in one embedding call, aggregated per job."""
        flat = [window for item in prepared for window in item.windows]
        vectors = await self._service.embed(flat)
        if vectors.shape[0] != len(flat):
            raise EmbeddingInferenceError("vector count does not match window count")
        records: list[EmbeddingRecord] = []
        offset = 0
        for item in prepared:
            count = len(item.windows)
            job_vector = aggregate_windows(vectors[offset : offset + count])
            offset += count
            records.append(
                EmbeddingRecord(
                    job_id=item.candidate.job_id,
                    input_hash=item.candidate.input_hash,
                    dim=int(job_vector.shape[0]),
                    window_count=count,
                    windows_truncated=item.windows_truncated,
                    token_count=item.token_count,
                    vector=vector_to_bytes(np.asarray(job_vector)),
                )
            )
        return records

    async def _write(
        self,
        records: Sequence[EmbeddingRecord],
        prepared: Sequence[_Prepared],
        now: datetime,
        errors: list[EmbedError],
    ) -> bool:
        """One transaction for ``records``. False (and nothing written) on a database error."""
        try:
            async with self._transaction():
                await self._repo.upsert(records, embedding_version=self.embedding_version, now=now)
        except Exception as exc:
            errors.append(EmbedError(step="write", type=type(exc).__name__))
            logger.warning(
                "Job embedding write failed (%s); %d jobs stay eligible; the run stops",
                type(exc).__name__,
                len(records),
                extra={"event": "job_embed_write_failed"},
            )
            return False
        return True

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self._session.in_transaction():
            async with self._session.begin_nested():
                yield
        else:
            async with self._session.begin():
                yield


async def _run_in_thread(func: Callable[..., T], *args: Any) -> T:
    """Run ``func`` in a worker thread; never return before the thread has returned.

    Awaiting ``anyio.to_thread.run_sync`` directly does not hold back a native
    asyncio ``task.cancel()`` (checked with anyio 4.16): the caller would end
    while the thread still runs. So, like ``EmbeddingService``, the thread runs in
    its own task that is never cancelled here, and the caller waits through a
    shielded loop. A cancellation received meanwhile is re-raised only after the
    thread has finished; the thread's own exception, if any, propagates.
    """
    worker = asyncio.create_task(anyio.to_thread.run_sync(func, *args))
    first_cancel: asyncio.CancelledError | None = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as exc:
            if worker.cancelled():  # the worker itself (event-loop shutdown)
                raise
            if first_cancel is None:
                first_cancel = exc
        except BaseException:  # noqa: BLE001 - the worker's own outcome, re-raised below
            pass
    if first_cancel is not None:
        raise first_cancel
    return worker.result()


def _percentile(values: Sequence[int], q: float) -> float | None:
    if not values:
        return None
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


# --- locked run and summary -------------------------------------------------------------


def build_embed_summary(
    *,
    trigger: Trigger,
    result: EmbedJobsResult | None,
    final_outcome: str,
    duration_seconds: float,
    embedding_version: str | None,
) -> dict[str, Any]:
    """Counts, flags, job IDs and error class names only."""
    if result is not None:
        body = asdict(result)
        body["failed_job_ids"] = list(result.failed_job_ids)
        body["errors"] = [asdict(e) for e in result.errors]
    else:
        body = {
            "outcome": None,
            "embedding_version": embedding_version,
            "selected": 0,
            "embedded": 0,
            "failed": 0,
            "up_to_date": 0,
            "more_pending": False,
            "windows": 0,
            "truncated_jobs": 0,
            "window_count_p50": None,
            "window_count_p95": None,
            "window_count_max": None,
            "lock_lost": False,
            "partial_failure": False,
            "failed_job_ids": [],
            "errors": [],
        }
    body.update(
        event="job_embed_summary",
        trigger=trigger,
        final_outcome=final_outcome,
        duration_seconds=round(duration_seconds, 3),
    )
    return body


def emit_embed_summary(**kwargs: Any) -> dict[str, Any]:
    """Log the summary as one JSON line and return it. Never raises."""
    summary = build_embed_summary(**kwargs)
    try:
        summary_logger.info(json.dumps(summary, sort_keys=True, default=str))
    except Exception:  # pragma: no cover - logging must never break a run
        logger.warning("Could not log the job embed summary", exc_info=True)
    return summary


async def embed_jobs_step(
    *,
    cfg: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    taxonomy_version: str,
    provider: EmbedderProvider,
    handle: LockHandle | None,
    trigger: Trigger,
    max_jobs: int,
) -> EmbedJobsResult:
    """Embed under a lock the caller already holds; logs exactly one summary.

    Raises:
        EmbeddingUnavailable (a ConfigurationError): the model cannot be loaded.
    """
    started = time.monotonic()
    result: EmbedJobsResult | None = None
    final_outcome = "error"
    version: str | None = None
    try:
        embedder = await _run_in_thread(provider)  # the model load, cancellation-safe
        version = embedding_version_for(embedder)
        service = EmbeddingService(
            lambda: embedder,
            max_concurrency=1,
            queue_timeout_seconds=cfg.EMBEDDING_QUEUE_TIMEOUT_SECONDS,
            inference_timeout_seconds=0,  # off for the CLI; Ctrl-C still stops it
        )
        async with session_factory() as session:
            result = await JobEmbedder(
                session=session,
                embedder=embedder,
                service=service,
                taxonomy_version=taxonomy_version,
                job_batch_size=cfg.EMBEDDING_JOB_BATCH_SIZE,
                max_jobs=max_jobs,
            ).run(lock=handle)
        final_outcome = result.outcome
        return result
    except ConfigurationError:
        final_outcome = "config_error"
        raise
    except asyncio.CancelledError:
        final_outcome = "cancelled"
        raise
    finally:
        emit_embed_summary(
            trigger=trigger,
            result=result,
            final_outcome=final_outcome,
            duration_seconds=time.monotonic() - started,
            embedding_version=version,
        )


async def run_embed_jobs(
    *,
    cfg: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    taxonomy_version: str,
    provider: EmbedderProvider,
    max_jobs: int,
    lock: LockFactory = job_sync_lock,
) -> EmbedJobsResult:
    """Take the shared job sync lock (``DRSY``/1), then run one embedding step.

    Raises:
        SyncAlreadyRunning: a sync or another embedding run holds the lock.
        ConfigurationError: unusable lock URL, or the model cannot be loaded.
    """
    started = time.monotonic()
    step_started = False
    try:
        async with lock(cfg) as handle:
            step_started = True
            return await embed_jobs_step(
                cfg=cfg,
                session_factory=session_factory,
                taxonomy_version=taxonomy_version,
                provider=provider,
                handle=handle,
                trigger="cli",
                max_jobs=max_jobs,
            )
    except SyncAlreadyRunning:
        emit_embed_summary(
            trigger="cli",
            result=None,
            final_outcome="skipped_lock_held",
            duration_seconds=time.monotonic() - started,
            embedding_version=None,
        )
        raise
    except ConfigurationError:
        if not step_started:  # the lock itself; the step logs its own summary
            emit_embed_summary(
                trigger="cli",
                result=None,
                final_outcome="config_error",
                duration_seconds=time.monotonic() - started,
                embedding_version=None,
            )
        raise
