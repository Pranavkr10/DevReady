"""Alembic migration tests: chain, upgrade/downgrade, drift, Postgres DDL, baseline guard.

Everything runs against throwaway SQLite files or Alembic's offline SQL mode.
"""

from __future__ import annotations

import io
import logging
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base
from tests.integration.conftest import BACKEND_ROOT, alembic_config, sqlite_url

EXPECTED_REVISIONS = [
    "0001_job_postings",
    "0002_skills_taxonomy",
    "0003_profiles_and_snapshots",
    "0004_analysis",
    "0005_job_normalization_metadata",
    "0006_job_embeddings",
]
TABLES_AT = {
    "0001_job_postings": {"job_postings"},
    "0002_skills_taxonomy": {"job_postings", "skills", "skill_aliases", "job_skills"},
    "0003_profiles_and_snapshots": {
        "job_postings",
        "skills",
        "skill_aliases",
        "job_skills",
        "developer_profiles",
        "profile_snapshots",
        "repositories",
        "repository_snapshots",
    },
    "0004_analysis": set(Base.metadata.tables) - {"job_embeddings"},
    "0005_job_normalization_metadata": set(Base.metadata.tables) - {"job_embeddings"},
    "0006_job_embeddings": set(Base.metadata.tables),
}
FAKE_PASSWORD = "npg_FAKEpassw0rd"


def _tables(db_file: Path) -> set[str]:
    with sqlite3.connect(db_file) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {name for (name,) in rows} - {"alembic_version", "sqlite_sequence"}


def _version(db_file: Path) -> str | None:
    with sqlite3.connect(db_file) as conn:
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:
            return None
    return row[0] if row else None


def _drift(db_file: Path) -> list:
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(conn, opts={"compare_type": True})
            return compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()


# --- revision chain ----------------------------------------------------------


def test_linear_revision_chain() -> None:
    script = ScriptDirectory.from_config(alembic_config("sqlite+aiosqlite://"))
    chain = [rev.revision for rev in reversed(list(script.walk_revisions()))]
    assert chain == EXPECTED_REVISIONS
    assert script.get_heads() == [EXPECTED_REVISIONS[-1]]
    # alembic_version.version_num is VARCHAR(32).
    assert all(len(rev) <= 32 for rev in chain)


# --- upgrade / downgrade -----------------------------------------------------


def test_step_by_step_upgrade_and_full_downgrade(tmp_path: Path) -> None:
    db_file = tmp_path / "steps.db"
    cfg = alembic_config(sqlite_url(db_file))

    for revision in EXPECTED_REVISIONS:
        command.upgrade(cfg, revision)
        assert _version(db_file) == revision
        assert _tables(db_file) == TABLES_AT[revision], revision

    for revision in reversed(EXPECTED_REVISIONS[:-1]):
        command.downgrade(cfg, revision)
        assert _tables(db_file) == TABLES_AT[revision], revision

    command.downgrade(cfg, "base")
    assert _tables(db_file) == set()
    assert _version(db_file) is None

    command.upgrade(cfg, "head")
    assert _tables(db_file) == TABLES_AT[EXPECTED_REVISIONS[-1]]


def test_upgrade_head_is_idempotent(tmp_path: Path) -> None:
    cfg = alembic_config(sqlite_url(tmp_path / "twice.db"))
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")
    assert _version(tmp_path / "twice.db") == EXPECTED_REVISIONS[-1]


def test_models_and_migrations_do_not_drift(tmp_path: Path) -> None:
    db_file = tmp_path / "drift.db"
    command.upgrade(alembic_config(sqlite_url(db_file)), "head")
    assert _drift(db_file) == []


def test_desc_indexes_exist_on_sqlite(tmp_path: Path) -> None:
    db_file = tmp_path / "idx.db"
    command.upgrade(alembic_config(sqlite_url(db_file)), "head")
    with sqlite3.connect(db_file) as conn:
        sql = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'index'"))
    assert "last_seen_at DESC" in sql["ix_job_postings_active_last_seen"]
    assert "fetched_at DESC" in sql["ix_profile_snapshots_developer_fetched"]
    assert "created_at DESC" in sql["ix_analysis_runs_developer_created"]
    assert "ix_job_postings_content_hash" in sql
    assert "ix_skill_aliases_skill_id" in sql


# --- PostgreSQL DDL (offline, no connection) ---------------------------------


def _postgres_sql(url: str) -> str:
    buffer = io.StringIO()
    cfg = alembic_config(url)
    cfg.output_buffer = buffer
    command.upgrade(cfg, "head", sql=True)
    return buffer.getvalue()


def test_postgres_ddl_renders_expected_types_and_constraints() -> None:
    neon_like = (
        f"postgresql://neondb_owner:{FAKE_PASSWORD}@ep-example-a1b2c3d4"
        ".ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    sql = _postgres_sql(neon_like)

    assert FAKE_PASSWORD not in sql
    assert sql.count("CREATE TABLE") == 14  # 13 app tables + alembic_version
    assert sql.strip().startswith("BEGIN;") and sql.strip().endswith("COMMIT;")
    assert sql.count("JSONB") == 15
    assert "id UUID NOT NULL" in sql
    assert "TIMESTAMP WITH TIME ZONE NOT NULL" in sql
    # job_postings keeps its existing JSON (not JSONB) columns.
    assert "tags JSON NOT NULL" in sql
    for index in (
        "ON job_postings (is_expired, last_seen_at DESC)",
        "ON profile_snapshots (developer_id, fetched_at DESC)",
        "ON analysis_runs (developer_id, created_at DESC)",
        "ON job_postings (content_hash)",
    ):
        assert index in sql, index
    for check in (
        "ck_skill_aliases_match_policy",
        "ck_analysis_runs_completed_run_consistency",
        "ck_analysis_runs_failed_run_has_error",
        "ck_developer_profiles_github_username_lowercase",
        "ck_job_matches_rank_positive",
    ):
        assert f"CONSTRAINT {check} CHECK" in sql, check
    assert "REFERENCES analysis_runs (id) ON DELETE SET NULL" in sql
    # NO ACTION foreign keys render without an ON DELETE clause.
    for fk in (
        "fk_job_matches_job_id_job_postings FOREIGN KEY(job_id) REFERENCES job_postings (id)",
        "fk_analysis_runs_profile_snapshot_id_profile_snapshots FOREIGN KEY(profile_snapshot_id) "
        "REFERENCES profile_snapshots (id)",
    ):
        line = next(ln for ln in sql.splitlines() if fk in ln)
        assert "ON DELETE" not in line, line
    assert "uq_job_postings_content_hash" not in sql


def test_0005_adds_normalization_metadata_on_postgres() -> None:
    sql = _postgres_sql(f"postgresql://u:{FAKE_PASSWORD}@ep-example.aws.neon.tech/neondb")
    for column in (
        "ADD COLUMN normalization_version SMALLINT DEFAULT 0 NOT NULL",
        "ADD COLUMN taxonomy_version VARCHAR(16)",
        "ADD COLUMN normalized_at TIMESTAMP WITH TIME ZONE",
        "ADD COLUMN provider_remote BOOLEAN",
    ):
        assert column in sql, column
    assert "ALTER TABLE job_matches ADD COLUMN job_content_hash VARCHAR(64);" in sql
    assert "CREATE INDEX ix_job_postings_versions ON job_postings " in sql
    assert (
        "ADD CONSTRAINT ck_job_postings_normalization_version_non_negative "
        "CHECK (normalization_version >= 0)"
    ) in sql


def test_0005_downgrade_keeps_existing_rows(tmp_path: Path) -> None:
    db_file = tmp_path / "down.db"
    cfg = alembic_config(sqlite_url(db_file))
    command.upgrade(cfg, "0004_analysis")
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO job_postings (id, external_id, content_hash, source, title, company, "
            "is_remote, employment_types, description_raw, description_clean, url, tags, "
            "required_skills, preferred_skills, first_seen_at, last_seen_at, expires_at, "
            "is_expired) VALUES ('00000000000000000000000000000001', 'j1', 'h', 'arbeitnow', "
            "'Dev', 'Acme', 0, '[]', '', '', 'u', '[]', '[]', '[]', '2026-12-01', "
            "'2026-12-01', '2026-12-31', 0)"
        )
    command.upgrade(cfg, "0005_job_normalization_metadata")
    with sqlite3.connect(db_file) as conn:
        # Existing rows become "unversioned" (stale), nothing else changes.
        assert conn.execute(
            "SELECT normalization_version, taxonomy_version, normalized_at, provider_remote "
            "FROM job_postings"
        ).fetchall() == [(0, None, None, None)]
        match_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(job_matches)")}
        assert match_columns["job_content_hash"][3] == 0  # nullable
    command.downgrade(cfg, "0004_analysis")
    with sqlite3.connect(db_file) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(job_postings)")}
        assert "normalization_version" not in columns
        match_columns = {row[1] for row in conn.execute("PRAGMA table_info(job_matches)")}
        assert "job_content_hash" not in match_columns
        assert conn.execute("SELECT count(*) FROM job_postings").fetchone() == (1,)
        index_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'ix_job_postings_active_last_seen'"
        ).fetchone()[0]
        assert "last_seen_at DESC" in index_sql


def test_pooler_migration_url_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    pooled = f"postgresql://u:{FAKE_PASSWORD}@ep-example-pooler.aws.neon.tech/neondb"
    with caplog.at_level(logging.WARNING, logger="alembic.env"):
        _postgres_sql(pooled)
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "pooler" in messages and "DATABASE_URL_UNPOOLED" in messages
    assert FAKE_PASSWORD not in messages


# --- baseline guard for existing databases -----------------------------------


def _create_all(db_file: Path, tables: list[str] | None = None) -> None:
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    selected = [Base.metadata.tables[name] for name in tables] if tables else None
    Base.metadata.create_all(engine, tables=selected)
    engine.dispose()


def test_refuses_to_migrate_a_create_all_database(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    _create_all(db_file, ["job_postings"])

    with pytest.raises(RuntimeError) as info:
        command.upgrade(alembic_config(sqlite_url(db_file)), "head")
    assert "job_postings" in str(info.value)
    assert "alembic stamp" in str(info.value)
    assert _version(db_file) is None  # nothing was applied


def test_baseline_pre_5_2_database_by_stamping_0001(tmp_path: Path) -> None:
    """Legacy DB: only job_postings, created by create_all() before Phase 5.2."""
    db_file = tmp_path / "legacy.db"
    # The pre-5.2 job_postings schema is exactly revision 0001 (see its
    # docstring); build it, then remove the version table as create_all() would
    # have left none. The current models carry later columns, so create_all()
    # cannot reproduce it any more.
    command.upgrade(alembic_config(sqlite_url(db_file)), "0001_job_postings")
    with sqlite3.connect(db_file) as conn:
        conn.execute("DROP TABLE alembic_version")
        conn.execute(
            "INSERT INTO job_postings (id, external_id, content_hash, source, title, company, "
            "is_remote, employment_types, description_raw, description_clean, url, tags, "
            "required_skills, preferred_skills, first_seen_at, last_seen_at, expires_at, "
            "is_expired) VALUES ('00000000000000000000000000000001', 'j1', 'h', 'arbeitnow', "
            "'Dev', 'Acme', 0, '[]', '', '', 'u', '[]', '[]', '[]', '2026-12-01', "
            "'2026-12-01', '2026-12-31', 0)"
        )

    cfg = alembic_config(sqlite_url(db_file))
    command.stamp(cfg, "0001_job_postings")
    command.upgrade(cfg, "head")

    assert _version(db_file) == EXPECTED_REVISIONS[-1]
    assert _drift(db_file) == []
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT count(*) FROM job_postings").fetchone() == (1,)


def test_baseline_full_create_all_database_by_stamping_head(tmp_path: Path) -> None:
    db_file = tmp_path / "full.db"
    _create_all(db_file)
    cfg = alembic_config(sqlite_url(db_file))

    with pytest.raises(RuntimeError):
        command.upgrade(cfg, "head")
    command.stamp(cfg, "head")
    assert _drift(db_file) == []


def test_alembic_ini_has_no_database_url() -> None:
    text = (BACKEND_ROOT / "alembic.ini").read_text(encoding="utf-8")
    assert "sqlalchemy.url" not in text.split("[loggers]")[0].replace("# ", "")


# --- 0006 job_embeddings -------------------------------------------------------------


def test_0006_creates_job_embeddings_on_postgres() -> None:
    sql = _postgres_sql(f"postgresql://u:{FAKE_PASSWORD}@ep-example.aws.neon.tech/neondb")
    table = sql[sql.index("CREATE TABLE job_embeddings") :]
    table = table[: table.index(";")]
    for fragment in (
        "embedding_version VARCHAR(128) NOT NULL",
        "input_hash VARCHAR(64) NOT NULL",
        "dim SMALLINT NOT NULL",
        "window_count SMALLINT NOT NULL",
        "windows_truncated BOOLEAN DEFAULT false NOT NULL",
        "token_count INTEGER NOT NULL",
        "vector BYTEA NOT NULL",
        "created_at TIMESTAMP WITH TIME ZONE NOT NULL",
        "CONSTRAINT ck_job_embeddings_dim_range CHECK (dim BETWEEN 1 AND 4096)",
        "CONSTRAINT ck_job_embeddings_window_count_positive CHECK (window_count >= 1)",
        "CONSTRAINT ck_job_embeddings_token_count_non_negative CHECK (token_count >= 0)",
        "CONSTRAINT ck_job_embeddings_vector_length CHECK (length(vector) = dim * 4)",
        "FOREIGN KEY(job_id) REFERENCES job_postings (id) ON DELETE CASCADE",
        "CONSTRAINT uq_job_embeddings_job_id_embedding_version UNIQUE (job_id, embedding_version)",
    ):
        assert fragment in table, fragment
    assert (
        "CREATE INDEX ix_job_embeddings_version_updated ON job_embeddings "
        "(embedding_version, updated_at)"
    ) in sql


def _insert_job(conn: sqlite3.Connection, job_hex: str) -> None:
    conn.execute(
        "INSERT INTO job_postings (id, external_id, content_hash, source, title, company, "
        "is_remote, employment_types, description_raw, description_clean, url, tags, "
        "required_skills, preferred_skills, first_seen_at, last_seen_at, expires_at, "
        f"is_expired) VALUES ('{job_hex}', 'j-{job_hex[-4:]}', 'h', 'arbeitnow', 'Dev', "
        "'Acme', 0, '[]', '', '', 'u', '[]', '[]', '[]', '2026-12-01', '2026-12-01', "
        "'2026-12-31', 0)"
    )


def _insert_embedding(
    conn: sqlite3.Connection, row_hex: str, job_hex: str, *, dim: int = 2, nbytes: int = 8
) -> None:
    conn.execute(
        "INSERT INTO job_embeddings (id, job_id, embedding_version, input_hash, dim, "
        "window_count, token_count, vector, created_at, updated_at) VALUES "
        f"('{row_hex}', '{job_hex}', 'v1', 'h', {dim}, 1, 3, ?, '2026-12-08', '2026-12-08')",
        (b"\x00" * nbytes,),
    )


def test_0006_enforces_constraints_and_cascades_on_sqlite(tmp_path: Path) -> None:
    db_file = tmp_path / "emb.db"
    command.upgrade(alembic_config(sqlite_url(db_file)), "head")
    job = "00000000000000000000000000000001"
    with sqlite3.connect(db_file) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        _insert_job(conn, job)
        _insert_embedding(conn, "000000000000000000000000000000a1", job)
        assert conn.execute("SELECT windows_truncated FROM job_embeddings").fetchone() == (
            0,
        )  # server default false
        with pytest.raises(sqlite3.IntegrityError, match="vector_length"):
            _insert_embedding(conn, "000000000000000000000000000000a2", job, nbytes=7)
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            _insert_embedding(conn, "000000000000000000000000000000a3", job)  # same version
        conn.execute(f"DELETE FROM job_postings WHERE id = '{job}'")
        assert conn.execute("SELECT count(*) FROM job_embeddings").fetchone() == (0,)


def test_0006_downgrade_drops_only_job_embeddings(tmp_path: Path) -> None:
    db_file = tmp_path / "down6.db"
    cfg = alembic_config(sqlite_url(db_file))
    command.upgrade(cfg, "head")
    job = "00000000000000000000000000000002"
    with sqlite3.connect(db_file) as conn:
        _insert_job(conn, job)
        _insert_embedding(conn, "000000000000000000000000000000b1", job)
    command.downgrade(cfg, "0005_job_normalization_metadata")
    assert "job_embeddings" not in _tables(db_file)
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT count(*) FROM job_postings").fetchone() == (1,)
    command.upgrade(cfg, "head")
    assert _version(db_file) == "0006_job_embeddings"
