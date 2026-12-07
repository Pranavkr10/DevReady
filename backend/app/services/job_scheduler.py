"""Opt-in periodic job ingestion that runs outside the user request path."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from app.services.job_ingestor import JobSyncResult
from app.services.sync_lock import SyncAlreadyRunning

logger = logging.getLogger(__name__)

SyncRunner = Callable[[], Awaitable[JobSyncResult]]


class PeriodicJobSync:
    """Runs a job sync on a fixed interval in a background asyncio task.

    A failed run is logged and the loop carries on, so one upstream outage
    never stops future syncs. Runs never overlap: the next interval starts
    after the previous run finishes.

    Development only; off by default and refused in production. Each run
    takes the job sync lock, so it never overlaps a CLI or endpoint sync. The
    scheduled path is ``python -m app.cli sync`` on a cron instance.
    """

    def __init__(
        self,
        run_sync: SyncRunner,
        *,
        interval_seconds: float,
        initial_delay_seconds: float = 0.0,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0.")
        if initial_delay_seconds < 0:
            raise ValueError("initial_delay_seconds must be >= 0.")
        self._run_sync = run_sync
        self._interval = interval_seconds
        self._initial_delay = initial_delay_seconds
        self._task: asyncio.Task[None] | None = None
        self.runs_completed = 0
        self.runs_failed = 0

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start the background loop. Calling it while running does nothing."""
        if self.is_running:
            return
        self._task = asyncio.create_task(self._loop(), name="periodic-job-sync")

    async def stop(self) -> None:
        """Cancel the loop and wait for it to finish."""
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def run_once(self) -> JobSyncResult | None:
        """Run one sync, logging the outcome. Returns None if the run failed."""
        try:
            result = await self._run_sync()
        except asyncio.CancelledError:
            raise
        except SyncAlreadyRunning:
            logger.info("Scheduled job sync skipped: another sync holds the lock")
            return None
        except Exception:
            self.runs_failed += 1
            logger.exception("Scheduled job sync failed")
            return None

        self.runs_completed += 1
        logger.info(
            "Scheduled job sync finished: source=%s outcome=%s, %d pages / %d unique jobs "
            "fetched; inserted=%d refreshed=%d expired=%d",
            result.source,
            result.outcome,
            result.pages_fetched,
            result.unique_jobs,
            result.inserted,
            result.refreshed,
            result.expired,
        )
        return result

    async def _loop(self) -> None:
        if self._initial_delay:
            await asyncio.sleep(self._initial_delay)
        while True:
            await self.run_once()
            await asyncio.sleep(self._interval)
