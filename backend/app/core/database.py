"""Async SQLAlchemy database engine, session factory, and declarative base."""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

from sqlalchemy import MetaData, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings
from app.core.db_url import build_engine_config

# Deterministic constraint/index names on every database. Alembic relies on
# them to find constraints again in later migrations and downgrades.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base class for all SQLAlchemy ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def create_db_engine(
    database_url: str,
    *,
    echo: bool = False,
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_recycle_seconds: int = 300,
    connect_timeout_seconds: float = 10.0,
) -> AsyncEngine:
    """Create an async engine for a raw (possibly libpq-style) database URL.

    PostgreSQL URLs are normalized for asyncpg (see ``app.core.db_url``).
    SQLite engines get ``PRAGMA foreign_keys=ON`` so cascades and foreign-key
    checks behave in tests as they do on PostgreSQL.
    """
    config = build_engine_config(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_recycle_seconds=pool_recycle_seconds,
        connect_timeout_seconds=connect_timeout_seconds,
        echo=echo,
    )
    engine = create_async_engine(
        config.url,
        connect_args=config.connect_args,
        # Keep statement parameters (job descriptions, profile data) out of
        # exception messages and logs.
        hide_parameters=True,
        **config.engine_kwargs,
    )
    if config.dialect_name == "sqlite":
        enable_sqlite_foreign_keys(engine)
    return engine


def enable_sqlite_foreign_keys(engine: AsyncEngine) -> None:
    """Turn on foreign-key enforcement for every new SQLite connection."""

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragma(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Return the lazily initialized singleton async database engine."""
    return create_db_engine(
        settings.DATABASE_URL.get_secret_value(),
        echo=settings.DATABASE_ECHO,
        pool_size=settings.DATABASE_POOL_SIZE,
        max_overflow=settings.DATABASE_MAX_OVERFLOW,
        pool_recycle_seconds=settings.DATABASE_POOL_RECYCLE_SECONDS,
        connect_timeout_seconds=settings.DATABASE_CONNECT_TIMEOUT_SECONDS,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the lazily initialized async session factory."""
    return async_sessionmaker(
        bind=get_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
