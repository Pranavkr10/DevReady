"""Shared fixtures for database integration tests.

``migrated_db_url`` builds a throwaway SQLite file by running the real Alembic
migrations (not create_all), so model tests exercise the production schema.
No test here touches Neon or any network database.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import create_db_engine

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def alembic_config(database_url: str) -> Config:
    """Alembic config pointed at ``database_url`` without touching settings or .env."""
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    return cfg


def sqlite_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


@pytest.fixture
def migrated_db_url(tmp_path: Path) -> Iterator[str]:
    url = sqlite_url(tmp_path / "devready_test.db")
    command.upgrade(alembic_config(url), "head")
    yield url


@pytest.fixture
async def db_session(migrated_db_url: str) -> AsyncIterator[AsyncSession]:
    # create_db_engine enables PRAGMA foreign_keys=ON for SQLite.
    engine = create_db_engine(migrated_db_url)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()
