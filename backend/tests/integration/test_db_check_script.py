"""Tests for scripts/db_check.py against SQLite (read-only diagnostics)."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path
from types import ModuleType

import pytest

from tests.integration.conftest import BACKEND_ROOT, sqlite_url


@pytest.fixture(scope="module")
def db_check() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "db_check", BACKEND_ROOT / "scripts" / "db_check.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_migrated_database_reports_head_and_no_drift(
    db_check: ModuleType, migrated_db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await db_check.run_check(migrated_db_url, label="test") == 0
    out = capsys.readouterr().out
    assert "alembic revision: 0005_job_normalization_metadata" in out
    assert "schema: at head, no drift" in out
    assert "tables (12)" in out


@pytest.mark.asyncio
async def test_unversioned_tables_are_flagged(
    db_check: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_file = tmp_path / "legacy.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE job_postings (id TEXT PRIMARY KEY)")
    assert await db_check.run_check(sqlite_url(db_file), label="test") == 1
    out = capsys.readouterr().out
    assert "alembic revision: none" in out
    assert "docs/database.md" in out


@pytest.mark.asyncio
async def test_connection_failure_is_reported_without_secrets(
    db_check: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_dir = tmp_path / "no" / "such" / "dir" / "x.db"
    assert await db_check.run_check(sqlite_url(missing_dir), label="test") == 2
    assert "CONNECTION FAILED" in capsys.readouterr().out


def test_postgres_target_description_hides_credentials(
    db_check: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.core.db_url import build_engine_config

    config = build_engine_config(
        "postgresql://neondb_owner:npg_FAKEpassw0rd@ep-x-pooler.aws.neon.tech/neondb"
        "?sslmode=require"
    )
    assert "npg_FAKEpassw0rd" not in config.safe_url
