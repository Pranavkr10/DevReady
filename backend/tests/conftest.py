"""Suite-wide safety fixtures.

Settings are read from backend/.env at import time, and a developer's .env may
hold a real (e.g. Neon) direct URL in DATABASE_URL_UNPOOLED. The job sync lock
connects to that URL, so every test runs with it cleared and DATABASE_URL on
SQLite: the lock then uses its in-process fallback, and no test can reach a
network database through settings. Tests that need PostgreSQL take an explicit
URL from DEVREADY_TEST_POSTGRES_URL instead (see tests/integration/test_postgres_lock.py).
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from app.core.config import settings


@pytest.fixture(autouse=True)
def _no_network_database_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DATABASE_MIGRATION_URL", None)
    if not settings.DATABASE_URL.get_secret_value().startswith("sqlite"):
        monkeypatch.setattr(
            settings, "DATABASE_URL", SecretStr("sqlite+aiosqlite:///./devready.db")
        )
