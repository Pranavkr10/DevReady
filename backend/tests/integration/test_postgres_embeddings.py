"""job_embeddings on a real PostgreSQL server (opt-in: ``pytest -m postgres``).

Skipped unless DEVREADY_TEST_POSTGRES_URL is set to a DIRECT URL of a
throwaway database (a Neon test branch or a local PostgreSQL) **already
upgraded to 0006_job_embeddings**; otherwise skipped with a reason. It never
migrates anything. Every statement runs in one transaction that is rolled back,
so nothing persists, not even on the test branch.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.database import create_db_engine

TEST_URL = os.environ.get("DEVREADY_TEST_POSTGRES_URL", "").strip()

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_URL, reason="DEVREADY_TEST_POSTGRES_URL is not set"),
]

_JOB_SQL = text(
    "INSERT INTO job_postings (id, external_id, content_hash, source, title, company, "
    "is_remote, employment_types, description_raw, description_clean, url, tags, "
    "required_skills, preferred_skills, first_seen_at, last_seen_at, expires_at, is_expired) "
    "VALUES (:id, :ext, 'h', 'test-0006', 'Dev', 'Acme', false, '[]', '', '', 'u', '[]', "
    "'[]', '[]', now(), now(), now() + interval '30 days', false)"
)
_EMB_SQL = text(
    "INSERT INTO job_embeddings (id, job_id, embedding_version, input_hash, dim, "
    "window_count, token_count, vector, created_at, updated_at) VALUES "
    "(:id, :job, :ver, 'h', 2, 1, 3, :vec, now(), now())"
)


async def test_job_embeddings_constraints_and_cascade_roll_back() -> None:
    engine = create_db_engine(TEST_URL)
    try:
        async with engine.connect() as conn:
            revision = await conn.scalar(text("SELECT version_num FROM alembic_version"))
            if revision != "0006_job_embeddings":
                pytest.skip(f"test database is at {revision!r}, not 0006_job_embeddings")
            # The SELECT above autobegan a read-only transaction. End it explicitly so
            # the test transaction below starts on a clean boundary.
            await conn.rollback()
            assert not conn.in_transaction()
            trans = await conn.begin()
            try:
                job = uuid.uuid4()
                await conn.execute(_JOB_SQL, {"id": job, "ext": f"t-{job.hex[:8]}"})
                await conn.execute(
                    _EMB_SQL, {"id": uuid.uuid4(), "job": job, "ver": "v1", "vec": b"\x00" * 8}
                )
                default = await conn.scalar(
                    text("SELECT windows_truncated FROM job_embeddings WHERE job_id = :j"),
                    {"j": job},
                )
                assert default is False

                for bad_params, constraint in (
                    ({"ver": "v2", "vec": b"\x00" * 7}, "ck_job_embeddings_vector_length"),
                    (
                        {"ver": "v1", "vec": b"\x00" * 8},
                        "uq_job_embeddings_job_id_embedding_version",
                    ),
                ):
                    savepoint = await conn.begin_nested()
                    with pytest.raises(IntegrityError, match=constraint):
                        await conn.execute(_EMB_SQL, {"id": uuid.uuid4(), "job": job, **bad_params})
                    await savepoint.rollback()

                await conn.execute(text("DELETE FROM job_postings WHERE id = :j"), {"j": job})
                remaining = await conn.scalar(
                    text("SELECT count(*) FROM job_embeddings WHERE job_id = :j"), {"j": job}
                )
                assert remaining == 0  # ON DELETE CASCADE
            finally:
                await trans.rollback()  # nothing persists
    finally:
        await engine.dispose()
