"""Alembic environment: async SQLAlchemy, direct (non-pooled) connection.

URL resolution (first match wins):
1. ``config.attributes["database_url"]`` (set programmatically, e.g. by tests);
2. ``DATABASE_URL_UNPOOLED``, else ``DATABASE_MIGRATION_URL``, from settings;
3. ``DATABASE_URL``.

The URL is normalized by ``app.core.db_url`` (asyncpg driver, verified TLS,
pooler-safe settings) and is never printed.
"""

from __future__ import annotations

import asyncio
import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.core.config import settings
from app.core.database import Base
from app.core.db_url import build_engine_config

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

logger = logging.getLogger("alembic.env")
target_metadata = Base.metadata


def _raw_database_url() -> str:
    explicit = config.attributes.get("database_url")
    if explicit:
        return str(explicit)
    return settings.migration_database_url()


def _engine_config():
    engine_config = build_engine_config(
        _raw_database_url(),
        connect_timeout_seconds=settings.DATABASE_CONNECT_TIMEOUT_SECONDS,
    )
    host = engine_config.url.host or ""
    if "-pooler" in host:
        logger.warning(
            "The migration URL points at a connection pooler. Run migrations over "
            "the direct connection: set DATABASE_URL_UNPOOLED (Neon: the URL without "
            "'-pooler')."
        )
    return engine_config


def _configure_kwargs(dialect_name: str) -> dict:
    return {
        "target_metadata": target_metadata,
        "compare_type": True,
        # SQLite cannot ALTER most constraints; batch mode recreates tables.
        "render_as_batch": dialect_name == "sqlite",
    }


def run_migrations_offline() -> None:
    """Emit SQL to stdout/buffer without connecting (alembic upgrade --sql)."""
    engine_config = _engine_config()
    context.configure(
        url=engine_config.url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **_configure_kwargs(engine_config.dialect_name),
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, **_configure_kwargs(connection.dialect.name))
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine_config = _engine_config()
    # NullPool: a migration run is one short-lived connection.
    engine = create_async_engine(
        engine_config.url,
        poolclass=pool.NullPool,
        connect_args=engine_config.connect_args,
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await engine.dispose()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        do_run_migrations(connection)
        return
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
