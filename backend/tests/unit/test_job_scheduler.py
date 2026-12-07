"""Unit tests for the opt-in periodic job sync loop."""

from __future__ import annotations

import asyncio

import pytest

from app.services.job_ingestor import JobSyncResult
from app.services.job_scheduler import PeriodicJobSync


def _result() -> JobSyncResult:
    return JobSyncResult(
        source="fake",
        outcome="feed_end_reached",
        pages_fetched=1,
        raw_items_fetched=2,
        unique_jobs=2,
        duplicates_skipped=0,
        inserted=2,
        refreshed=0,
        content_changed=0,
        reposts_merged=0,
        expired=0,
        cap_reached=False,
        rate_limited=False,
        truncated=False,
        partial_failure=False,
    )


@pytest.mark.asyncio
async def test_scheduler_runs_repeatedly_and_survives_failures() -> None:
    calls = 0

    async def flaky_sync() -> JobSyncResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("upstream down")
        return _result()

    scheduler = PeriodicJobSync(flaky_sync, interval_seconds=0.01)
    scheduler.start()
    for _ in range(200):
        if scheduler.runs_completed >= 2:
            break
        await asyncio.sleep(0.01)
    await scheduler.stop()

    assert scheduler.runs_failed == 1
    assert scheduler.runs_completed >= 2
    assert scheduler.is_running is False


@pytest.mark.asyncio
async def test_scheduler_start_is_idempotent_and_stop_is_safe() -> None:
    async def sync() -> JobSyncResult:
        return _result()

    scheduler = PeriodicJobSync(sync, interval_seconds=60, initial_delay_seconds=60)
    await scheduler.stop()  # stopping before start is a no-op
    scheduler.start()
    first_task = scheduler._task
    scheduler.start()
    assert scheduler._task is first_task
    await scheduler.stop()
    assert scheduler.runs_completed == 0


def test_scheduler_rejects_invalid_intervals() -> None:
    async def sync() -> JobSyncResult:
        return _result()

    with pytest.raises(ValueError):
        PeriodicJobSync(sync, interval_seconds=0)
    with pytest.raises(ValueError):
        PeriodicJobSync(sync, interval_seconds=1, initial_delay_seconds=-1)
