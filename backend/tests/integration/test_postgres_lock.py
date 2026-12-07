"""Advisory lock against a real PostgreSQL server (opt-in: ``pytest -m postgres``).

Skipped unless DEVREADY_TEST_POSTGRES_URL is set to a DIRECT (unpooled) URL of a
throwaway database, e.g. a Neon test branch or a local Postgres. It never reads
DATABASE_URL / DATABASE_URL_UNPOOLED from settings or .env, and it only takes and
releases advisory locks: no tables are read or written.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services.sync_lock import (
    JOB_SYNC_LOCK_NAMESPACE,
    JOB_SYNC_LOCK_OBJECT,
    LOCK_APPLICATION_NAME,
    SyncAlreadyRunning,
    job_sync_lock,
    lock_connector,
)

TEST_URL = os.environ.get("DEVREADY_TEST_POSTGRES_URL", "").strip()

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_URL, reason="DEVREADY_TEST_POSTGRES_URL is not set"),
]


def _cfg() -> Settings:
    base = Settings(_env_file=None).model_dump()
    base.update(
        {
            "DATABASE_URL": SecretStr("sqlite+aiosqlite:///./unused.db"),
            "DATABASE_MIGRATION_URL": SecretStr(TEST_URL),
            "APP_ENV": "test",
        }
    )
    return Settings.model_construct(**base)


async def test_second_holder_is_refused_until_the_first_releases() -> None:
    cfg = _cfg()
    async with job_sync_lock(cfg):
        with pytest.raises(SyncAlreadyRunning):
            async with job_sync_lock(cfg):
                pass
    async with job_sync_lock(cfg):  # released
        pass


async def test_lock_holder_is_visible_in_pg_locks_with_its_application_name() -> None:
    cfg = _cfg()
    connect = lock_connector(cfg)
    assert connect is not None
    observer = await connect()
    try:
        async with job_sync_lock(cfg):
            holders = await observer.fetchval(
                """
                SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid)
                WHERE l.locktype = 'advisory' AND l.classid = $1 AND l.objid = $2
                  AND l.granted AND a.application_name = $3
                """,
                JOB_SYNC_LOCK_NAMESPACE,
                JOB_SYNC_LOCK_OBJECT,
                LOCK_APPLICATION_NAME,
            )
            assert holders == 1
    finally:
        await observer.close()


async def test_closing_the_holding_connection_releases_the_lock() -> None:
    cfg = _cfg()
    connect = lock_connector(cfg)
    assert connect is not None
    holder = await connect()
    assert await holder.fetchval(
        "SELECT pg_try_advisory_lock($1, $2)", JOB_SYNC_LOCK_NAMESPACE, JOB_SYNC_LOCK_OBJECT
    )
    with pytest.raises(SyncAlreadyRunning):
        async with job_sync_lock(cfg):
            pass

    holder.terminate()  # simulates a crashed sync process
    for _ in range(50):  # the server notices the closed session almost at once
        try:
            async with job_sync_lock(cfg):
                return
        except SyncAlreadyRunning:
            await asyncio.sleep(0.1)
    pytest.fail("lock was not released after the holding connection closed")
