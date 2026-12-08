"""Cross-process lock so only one job sync runs at a time.

PostgreSQL: a session-level advisory lock, ``pg_try_advisory_lock(ns, obj)``,
held on one dedicated connection for the whole sync.

- The connection is a raw asyncpg connection on the **direct, unpooled** URL
  (``DATABASE_URL_UNPOOLED`` / ``DATABASE_MIGRATION_URL``). Session-level
  advisory locks do not survive PgBouncer transaction pooling, so a pooled
  host ("-pooler") is refused.
- It never comes from the SQLAlchemy pool and does nothing but lock and unlock.
  Data writes still go through the pooled engine's sessions.
- Heartbeat: while held, every ``heartbeat_seconds`` (default 30) the lock
  connection checks in ``pg_locks`` that this session still holds this lock
  (10 s timeout). An error, a timeout or "not held" marks the yielded
  ``LockHandle`` as lost; the sync checks ``handle.lost`` before each page and
  stops (P1, a correction to Phase 5.4.1). The heartbeat never overlaps another
  operation on the connection: release waits for an in-flight check first.
- Release: ``pg_advisory_unlock`` in ``finally`` (5 s timeout), then the
  connection is closed. Closing the session releases the lock on the server in
  every case, including a crash, a lost connection or a cancelled task.

SQLite (local development and tests only): a process-local flag. It does not
protect against a second process, and its handle is never lost.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal, Protocol

from app.core.config import Settings
from app.core.db_url import build_engine_config
from app.core.exceptions import ConfigurationError, DevReadyError

logger = logging.getLogger(__name__)

# Two-int advisory key: namespace 0x44525359 is "DRSY" in ASCII (DevReady
# SYnc); object 1 is the job sync.
JOB_SYNC_LOCK_NAMESPACE = 0x44525359
JOB_SYNC_LOCK_OBJECT = 1
LOCK_APPLICATION_NAME = "devready-sync-lock"
LOCK_COMMAND_TIMEOUT_SECONDS = 10.0
RELEASE_TIMEOUT_SECONDS = 5.0
HEARTBEAT_SECONDS = 30.0

_TRY_LOCK_SQL = "SELECT pg_try_advisory_lock($1, $2)"
_UNLOCK_SQL = "SELECT pg_advisory_unlock($1, $2)"
# Two-int advisory locks appear in pg_locks as classid = key 1, objid = key 2,
# objsubid = 2. True only while *this* session holds *this* lock.
_HELD_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
    "AND pid = pg_backend_pid() AND classid = $1 AND objid = $2 "
    "AND objsubid = 2 AND granted)"
)

LostReason = Literal["heartbeat_failed", "heartbeat_timeout", "not_held"]


class LockHandle:
    """Yielded while the lock is held. ``lost`` turns True (for good) if the lock
    is presumed lost; the holder must then stop at its next check point."""

    def __init__(self) -> None:
        self._lost_reason: LostReason | None = None

    @property
    def lost(self) -> bool:
        return self._lost_reason is not None

    @property
    def lost_reason(self) -> LostReason | None:
        return self._lost_reason

    def mark_lost(self, reason: LostReason) -> None:
        if self._lost_reason is None:
            self._lost_reason = reason


class SyncAlreadyRunning(DevReadyError):
    """Another job sync holds the lock. HTTP 409 for the endpoint, exit 75 for the CLI."""

    def __init__(self) -> None:
        super().__init__("job_sync_in_progress")


class LockConnection(Protocol):
    """The part of ``asyncpg.Connection`` the lock uses (fakeable in tests)."""

    async def fetchval(self, query: str, *args: Any) -> Any: ...

    async def close(self, *, timeout: float | None = None) -> None: ...

    def terminate(self) -> None: ...


ConnectFn = Callable[[], Awaitable[LockConnection]]


def lock_connector(cfg: Settings) -> ConnectFn | None:
    """How to open the lock connection, or None for the in-process (SQLite) lock.

    Uses the direct URL when set. Without it, DATABASE_URL is used only when it
    is SQLite, or a non-pooled PostgreSQL URL outside production.

    Raises:
        ConfigurationError: the lock URL is a pooled ("-pooler") host, or no
            direct URL is set while APP_ENV=production and DATABASE_URL is
            PostgreSQL.
    """
    direct = (
        cfg.DATABASE_MIGRATION_URL.get_secret_value().strip() if cfg.DATABASE_MIGRATION_URL else ""
    )
    runtime = cfg.DATABASE_URL.get_secret_value()
    if direct:
        raw_url = direct
    else:
        if build_engine_config(runtime).dialect_name == "sqlite":
            return None
        if cfg.APP_ENV.strip().lower() == "production":
            raise ConfigurationError(
                "DATABASE_URL_UNPOOLED must be set in production: the job sync lock needs "
                "a direct (unpooled) PostgreSQL connection."
            )
        raw_url = runtime

    config = build_engine_config(
        raw_url,
        connect_timeout_seconds=cfg.DATABASE_CONNECT_TIMEOUT_SECONDS,
    )
    if config.dialect_name == "sqlite":
        return None
    host = config.url.host or ""
    if "-pooler" in host:
        raise ConfigurationError(
            "The job sync lock needs the direct PostgreSQL URL, but the configured host is "
            "a connection pooler ('-pooler'). Set DATABASE_URL_UNPOOLED to the direct URL."
        )

    url = config.url
    ssl = config.connect_args.get("ssl")
    timeout = config.connect_args.get("timeout", cfg.DATABASE_CONNECT_TIMEOUT_SECONDS)

    async def connect() -> LockConnection:
        import asyncpg  # imported lazily: SQLite-only environments never need it

        connection: LockConnection = await asyncpg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            database=url.database,
            ssl=ssl,
            timeout=timeout,
            command_timeout=LOCK_COMMAND_TIMEOUT_SECONDS,
            statement_cache_size=0,
            server_settings={"application_name": LOCK_APPLICATION_NAME},
        )
        return connection

    return connect


@asynccontextmanager
async def job_sync_lock(cfg: Settings) -> AsyncIterator[LockHandle]:
    """Hold the job sync lock for the duration of the block; yields its ``LockHandle``.

    Raises:
        SyncAlreadyRunning: another sync holds the lock.
        ConfigurationError: see ``lock_connector``.
    """
    connect = lock_connector(cfg)
    if connect is None:
        async with in_process_lock() as handle:
            yield handle
    else:
        async with advisory_lock(
            connect, heartbeat_seconds=cfg.JOB_SYNC_LOCK_HEARTBEAT_SECONDS
        ) as handle:
            yield handle


@asynccontextmanager
async def advisory_lock(
    connect: ConnectFn,
    *,
    namespace: int = JOB_SYNC_LOCK_NAMESPACE,
    obj: int = JOB_SYNC_LOCK_OBJECT,
    heartbeat_seconds: float = HEARTBEAT_SECONDS,
    heartbeat_timeout_seconds: float = LOCK_COMMAND_TIMEOUT_SECONDS,
) -> AsyncIterator[LockHandle]:
    """Session-level advisory lock on a dedicated connection (see module docstring)."""
    conn = await connect()
    try:
        acquired = await conn.fetchval(_TRY_LOCK_SQL, namespace, obj)
    except BaseException:
        await _close(conn)
        raise
    if not acquired:
        await _close(conn)
        raise SyncAlreadyRunning()

    handle = LockHandle()
    stop = asyncio.Event()
    heartbeat = asyncio.create_task(
        _heartbeat(
            conn,
            handle,
            stop,
            namespace=namespace,
            obj=obj,
            interval=heartbeat_seconds,
            timeout=heartbeat_timeout_seconds,
        ),
        name="job-sync-lock-heartbeat",
    )
    try:
        yield handle
    finally:
        stop.set()
        # Never overlap the heartbeat's query: wait for it before unlocking.
        try:
            await asyncio.shield(heartbeat)
        except asyncio.CancelledError:
            # Cancelled again while waiting: the connection may be mid-query, so it
            # is not reused. Terminating it ends the session and frees the lock.
            heartbeat.cancel()
            conn.terminate()
            raise
        await _release(conn, namespace=namespace, obj=obj)


async def _heartbeat(
    conn: LockConnection,
    handle: LockHandle,
    stop: asyncio.Event,
    *,
    namespace: int,
    obj: int,
    interval: float,
    timeout: float,
) -> None:
    """Check every ``interval`` that this session still holds the lock, until ``stop``."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        reason: LostReason | None = None
        try:
            held = await asyncio.wait_for(conn.fetchval(_HELD_SQL, namespace, obj), timeout)
            if not held:
                reason = "not_held"
        except TimeoutError:
            reason = "heartbeat_timeout"
        except Exception:
            reason = "heartbeat_failed"
        if reason is not None:
            handle.mark_lost(reason)
            logger.warning(
                "Job sync lock presumed lost (%s); the sync stops at its next check point.",
                reason,
                extra={"event": "job_sync_lock_lost", "reason": reason},
            )
            return


_in_process_held = False


@asynccontextmanager
async def in_process_lock() -> AsyncIterator[LockHandle]:
    """Non-blocking process-local lock for SQLite (development and tests); never lost."""
    global _in_process_held
    if _in_process_held:
        raise SyncAlreadyRunning()
    _in_process_held = True
    try:
        yield LockHandle()
    finally:
        _in_process_held = False


async def _release(conn: LockConnection, *, namespace: int, obj: int) -> None:
    cancelled = False
    try:
        unlocked = await asyncio.wait_for(
            asyncio.shield(conn.fetchval(_UNLOCK_SQL, namespace, obj)),
            timeout=RELEASE_TIMEOUT_SECONDS,
        )
        if not unlocked:
            logger.warning("Job sync lock was no longer held at release.")
    except asyncio.CancelledError:
        cancelled = True
    except Exception:
        # Closing the connection below ends the session, which releases the lock.
        logger.warning("Advisory unlock failed; closing the lock connection.", exc_info=True)
    await _close(conn)
    if cancelled:
        raise asyncio.CancelledError


async def _close(conn: LockConnection) -> None:
    try:
        await conn.close(timeout=RELEASE_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        conn.terminate()
        raise
    except Exception:
        logger.warning("Closing the lock connection failed; terminating it.", exc_info=True)
        conn.terminate()
