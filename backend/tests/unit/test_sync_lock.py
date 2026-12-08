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


# --- heartbeat (P1) ----------------------------------------------------------------------------


class HeartbeatConnection:
    """Fake lock connection that fails the test if two operations ever overlap."""

    def __init__(
        self,
        *,
        held: bool = True,
        fail_after: int | None = None,
        hang_after: int | None = None,
        check_delay: float = 0.0,
    ) -> None:
        self.held = held
        self.fail_after = fail_after
        self.hang_after = hang_after
        self.check_delay = check_delay
        self.events: list[tuple[str, float]] = []
        self.checks = 0
        self._busy = False
        self.closed = False
        self.terminated = False

    async def fetchval(self, query: str, *args: Any) -> Any:
        assert not self._busy, "overlapping operations on the lock connection"
        self._busy = True
        kind = "lock" if "pg_try" in query else "unlock" if "unlock" in query else "check"
        self.events.append((f"{kind}:start", asyncio.get_running_loop().time()))
        try:
            if kind == "lock":
                return True
            if kind == "unlock":
                return True
            self.checks += 1
            if self.hang_after is not None and self.checks > self.hang_after:
                await asyncio.sleep(3600)
            await asyncio.sleep(self.check_delay)
            if self.fail_after is not None and self.checks > self.fail_after:
                raise OSError("connection reset")
            return self.held
        finally:
            self.events.append((f"{kind}:end", asyncio.get_running_loop().time()))
            self._busy = False

    async def close(self, *, timeout: float | None = None) -> None:
        self.closed = True

    def terminate(self) -> None:
        self.terminated = True


def _hb(conn: HeartbeatConnection, **kwargs):
    defaults = {"heartbeat_seconds": 0.05, "heartbeat_timeout_seconds": 0.2}
    return advisory_lock(_connector(conn), **{**defaults, **kwargs})


def _kinds(conn: HeartbeatConnection) -> list[str]:
    return [name for name, _ in conn.events]


async def test_heartbeat_checks_ownership_while_held_and_stops_after_release() -> None:
    conn = HeartbeatConnection()
    async with _hb(conn) as handle:
        await asyncio.sleep(0.3)
        assert not handle.lost
    checks_at_release = conn.checks
    assert checks_at_release >= 3
    held_sql = [q for q in sync_lock._HELD_SQL.split() if q]
    assert "pg_locks" in held_sql and "pg_backend_pid()" in held_sql
    await asyncio.sleep(0.2)
    assert conn.checks == checks_at_release  # no heartbeat after release
    assert _kinds(conn)[-2:] == ["unlock:start", "unlock:end"]
    assert conn.closed


async def test_a_failing_heartbeat_marks_the_lock_lost(caplog) -> None:
    conn = HeartbeatConnection(fail_after=1)
    with caplog.at_level("WARNING", logger="app.services.sync_lock"):
        async with _hb(conn) as handle:
            await asyncio.sleep(0.3)
            assert (handle.lost, handle.lost_reason) == (True, "heartbeat_failed")
    assert conn.checks == 2  # the loop stopped after the failure
    lost = [r for r in caplog.records if getattr(r, "event", None) == "job_sync_lock_lost"]
    assert len(lost) == 1
    assert FAKE_PASSWORD not in caplog.text and "postgres" not in caplog.text.lower()


async def test_a_hanging_heartbeat_times_out() -> None:
    conn = HeartbeatConnection(hang_after=0)
    async with _hb(conn, heartbeat_timeout_seconds=0.1) as handle:
        await asyncio.sleep(0.4)
        assert handle.lost_reason == "heartbeat_timeout"


async def test_not_holding_the_lock_marks_it_lost() -> None:
    conn = HeartbeatConnection(held=False)
    async with _hb(conn) as handle:
        await asyncio.sleep(0.2)
        assert handle.lost_reason == "not_held"


async def test_release_waits_for_an_in_flight_heartbeat() -> None:
    conn = HeartbeatConnection(check_delay=0.2)
    async with _hb(conn, heartbeat_timeout_seconds=1.0):
        await asyncio.sleep(0.1)  # a check (0.05 s interval) is now in flight
        assert _kinds(conn)[-1] == "check:start"
    kinds = _kinds(conn)
    unlock = kinds.index("unlock:start")
    assert kinds[unlock - 1] == "check:end"  # the check finished before the unlock began
    assert conn.closed  # the fake would have failed on any overlap


async def test_cancellation_during_an_in_flight_heartbeat_terminates_the_connection() -> None:
    conn = HeartbeatConnection(check_delay=5.0)
    entered = asyncio.Event()

    async def holder() -> None:
        async with _hb(conn, heartbeat_timeout_seconds=10.0):
            entered.set()
            await asyncio.sleep(3600)

    task = asyncio.create_task(holder())
    await entered.wait()
    await asyncio.sleep(0.1)  # a slow check is in flight
    task.cancel()
    await asyncio.sleep(0.05)
    task.cancel()  # cancelled again while release waits for the heartbeat
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conn.terminated
    assert "unlock:start" not in _kinds(conn)  # never reused mid-query


async def test_in_process_lock_handle_is_never_lost() -> None:
    async with in_process_lock() as handle:
        await asyncio.sleep(0.05)
        assert handle.lost is False and handle.lost_reason is None


def test_handle_keeps_the_first_reason() -> None:
    handle = sync_lock.LockHandle()
    handle.mark_lost("heartbeat_timeout")
    handle.mark_lost("not_held")
    assert handle.lost_reason == "heartbeat_timeout"
