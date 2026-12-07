"""Unit tests for the job sync lock wrapper (fake connection; no database)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.services import sync_lock
from app.services.sync_lock import (
    JOB_SYNC_LOCK_NAMESPACE,
    JOB_SYNC_LOCK_OBJECT,
    SyncAlreadyRunning,
    advisory_lock,
    in_process_lock,
    job_sync_lock,
    lock_connector,
)

FAKE_PASSWORD = "npg_FAKEpassw0rd"


class FakeConnection:
    def __init__(
        self,
        *,
        acquired: bool = True,
        fail_unlock: bool = False,
        fail_close: bool = False,
        hang_unlock: bool = False,
    ) -> None:
        self.acquired = acquired
        self.fail_unlock = fail_unlock
        self.fail_close = fail_close
        self.hang_unlock = hang_unlock
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.closed = False
        self.terminated = False

    async def fetchval(self, query: str, *args: Any) -> Any:
        self.queries.append((query, args))
        if "pg_try_advisory_lock" in query:
            return self.acquired
        if self.hang_unlock:
            await asyncio.sleep(3600)
        if self.fail_unlock:
            raise OSError("connection lost")
        return True

    async def close(self, *, timeout: float | None = None) -> None:
        if self.fail_close:
            raise OSError("close failed")
        self.closed = True

    def terminate(self) -> None:
        self.terminated = True


def _connector(conn: FakeConnection):
    async def connect() -> FakeConnection:
        return conn

    return connect


def _sql(conn: FakeConnection) -> list[str]:
    return [query.split("(")[0].removeprefix("SELECT ") for query, _ in conn.queries]


async def test_lock_is_taken_on_one_connection_and_released() -> None:
    conn = FakeConnection()
    async with advisory_lock(_connector(conn)):
        assert _sql(conn) == ["pg_try_advisory_lock"]
        assert conn.closed is False  # held for the whole block

    assert _sql(conn) == ["pg_try_advisory_lock", "pg_advisory_unlock"]
    assert all(args == (JOB_SYNC_LOCK_NAMESPACE, JOB_SYNC_LOCK_OBJECT) for _, args in conn.queries)
    assert conn.closed is True


async def test_lock_held_elsewhere_raises_and_closes_the_connection() -> None:
    conn = FakeConnection(acquired=False)
    entered = False
    with pytest.raises(SyncAlreadyRunning):
        async with advisory_lock(_connector(conn)):
            entered = True
    assert entered is False
    assert _sql(conn) == ["pg_try_advisory_lock"]  # never unlocks a lock it does not hold
    assert conn.closed is True


async def test_lock_is_released_when_the_body_raises() -> None:
    conn = FakeConnection()
    with pytest.raises(RuntimeError):
        async with advisory_lock(_connector(conn)):
            raise RuntimeError("sync failed")
    assert _sql(conn)[-1] == "pg_advisory_unlock"
    assert conn.closed is True


async def test_lock_is_released_when_the_task_is_cancelled() -> None:
    conn = FakeConnection()
    started = asyncio.Event()

    async def hold() -> None:
        async with advisory_lock(_connector(conn)):
            started.set()
            await asyncio.sleep(3600)

    task = asyncio.create_task(hold())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _sql(conn)[-1] == "pg_advisory_unlock"
    assert conn.closed is True


async def test_failed_unlock_still_closes_the_connection() -> None:
    conn = FakeConnection(fail_unlock=True)
    async with advisory_lock(_connector(conn)):
        pass
    assert conn.closed is True  # closing the session releases the lock on the server


async def test_hanging_unlock_times_out_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync_lock, "RELEASE_TIMEOUT_SECONDS", 0.01)
    conn = FakeConnection(hang_unlock=True)
    async with advisory_lock(_connector(conn)):
        pass
    assert conn.closed is True


async def test_failed_close_terminates_the_connection() -> None:
    conn = FakeConnection(fail_close=True)
    async with advisory_lock(_connector(conn)):
        pass
    assert conn.terminated is True


async def test_in_process_lock_rejects_a_second_holder_and_frees_on_exit() -> None:
    async with in_process_lock():
        with pytest.raises(SyncAlreadyRunning):
            async with in_process_lock():
                pass
    async with in_process_lock():  # free again
        pass


async def test_in_process_lock_frees_after_an_exception() -> None:
    with pytest.raises(RuntimeError):
        async with in_process_lock():
            raise RuntimeError("boom")
    async with in_process_lock():
        pass


# --- choosing the lock target -------------------------------------------------


def _settings(**values: Any) -> Settings:
    base: dict[str, Any] = {
        "DATABASE_URL": SecretStr("sqlite+aiosqlite:///./t.db"),
        "DATABASE_MIGRATION_URL": None,
        "APP_ENV": "development",
    }
    base.update(values)
    return Settings.model_construct(**{**Settings(_env_file=None).model_dump(), **base})


def test_sqlite_without_direct_url_uses_the_in_process_lock() -> None:
    assert lock_connector(_settings()) is None


def test_direct_url_is_used_for_the_lock() -> None:
    direct = f"postgresql://u:{FAKE_PASSWORD}@ep-example.aws.neon.tech/db?sslmode=require"
    assert callable(lock_connector(_settings(DATABASE_MIGRATION_URL=SecretStr(direct))))


def test_empty_direct_url_counts_as_unset() -> None:
    assert lock_connector(_settings(DATABASE_MIGRATION_URL=SecretStr("  "))) is None


def test_pooled_host_is_refused_without_leaking_the_password() -> None:
    pooled = f"postgresql://u:{FAKE_PASSWORD}@ep-example-pooler.aws.neon.tech/db"
    with pytest.raises(ConfigurationError) as info:
        lock_connector(_settings(DATABASE_MIGRATION_URL=SecretStr(pooled)))
    assert "-pooler" in str(info.value)
    assert FAKE_PASSWORD not in str(info.value)


def test_pooled_runtime_url_without_direct_url_is_refused() -> None:
    pooled = f"postgresql://u:{FAKE_PASSWORD}@ep-example-pooler.aws.neon.tech/db"
    with pytest.raises(ConfigurationError):
        lock_connector(_settings(DATABASE_URL=SecretStr(pooled)))


def test_production_requires_a_direct_url() -> None:
    direct_like = f"postgresql://u:{FAKE_PASSWORD}@db.internal/db"
    with pytest.raises(ConfigurationError) as info:
        lock_connector(_settings(DATABASE_URL=SecretStr(direct_like), APP_ENV="production"))
    assert "DATABASE_URL_UNPOOLED" in str(info.value)


def test_development_may_lock_on_a_non_pooled_runtime_url() -> None:
    local = "postgresql://u:pw@localhost:5432/devready"
    assert callable(lock_connector(_settings(DATABASE_URL=SecretStr(local))))


async def test_job_sync_lock_on_sqlite_settings_is_exclusive() -> None:
    cfg = _settings()
    async with job_sync_lock(cfg):
        with pytest.raises(SyncAlreadyRunning):
            async with job_sync_lock(cfg):
                pass
