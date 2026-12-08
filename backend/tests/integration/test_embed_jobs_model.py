"""embed-jobs with the real MiniLM ONNX model (opt-in: ``pytest -m model``).

Skipped unless DEVREADY_TEST_MODEL_DIR points at the pinned model files.
SQLite only; nothing is downloaded.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from app.models.embedding import JobEmbedding, vector_from_bytes
from app.models.job import JobPosting
from app.services.embeddings.loader import load_onnx_embedder
from app.services.embeddings.service import EmbeddingService
from app.services.embeddings.version import EMBEDDING_VERSION
from app.services.job_embedder import JobEmbedder
from app.services.job_ingestor import NORMALIZATION_VERSION

MODEL_DIR = os.environ.get("DEVREADY_TEST_MODEL_DIR", "").strip()
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(not MODEL_DIR, reason="DEVREADY_TEST_MODEL_DIR is not set"),
]


async def test_real_embed_jobs_writes_production_version_vectors(db_session) -> None:
    embedder = load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=16)
    long_description = " ".join(
        f"Sentence {i} about Python services, PostgreSQL tuning and Docker deployments."
        for i in range(400)
    )
    jobs = [
        ("Senior Python Engineer", ["python", "fastapi"], "Build FastAPI services on AWS."),
        ("Frontend Developer", ["react", "typescript"], "React and TypeScript UI work."),
        ("Platform Engineer", ["kubernetes"], long_description),
    ]
    for i, (title, skills, description) in enumerate(jobs):
        db_session.add(
            JobPosting(
                id=uuid.uuid4(),
                external_id=f"m-{i}",
                content_hash=uuid.uuid4().hex * 2,
                source="arbeitnow",
                title=title,
                company="Acme",
                url=f"https://example.test/{i}",
                description_clean=description,
                required_skills=skills,
                preferred_skills=[],
                first_seen_at=NOW,
                last_seen_at=NOW,
                expires_at=NOW + timedelta(days=30),
                is_expired=False,
                normalization_version=NORMALIZATION_VERSION,
                taxonomy_version="tax-test",
            )
        )
    await db_session.commit()

    result = await JobEmbedder(
        session=db_session,
        embedder=embedder,
        service=EmbeddingService(lambda: embedder, inference_timeout_seconds=0),
        taxonomy_version="tax-test",
        job_batch_size=2,
    ).run(now=NOW)

    assert result.embedding_version == EMBEDDING_VERSION
    assert (result.outcome, result.embedded) == ("completed", 3)
    assert result.truncated_jobs == 1  # the 400-sentence job exceeds 16 windows
    rows = (await db_session.execute(select(JobEmbedding))).scalars().all()
    assert {row.embedding_version for row in rows} == {EMBEDDING_VERSION}
    for row in rows:
        assert row.dim == 384
        vector = vector_from_bytes(row.vector, row.dim)
        assert np.isfinite(vector).all()
        assert abs(float(np.linalg.norm(vector)) - 1.0) < 1e-5
        assert 1 <= row.window_count <= 16
