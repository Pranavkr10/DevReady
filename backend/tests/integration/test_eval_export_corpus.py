"""Corpus export: read-only, eligible jobs only, never overwrites without --force."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import JobPosting
from evaluation.dataset import load_corpus
from evaluation.export_corpus import export

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _posting(title: str, *, required=(), preferred=(), expired=False) -> JobPosting:
    return JobPosting(
        id=uuid.uuid4(),
        external_id=title.lower().replace(" ", "-"),
        content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        source="arbeitnow",
        title=title,
        company="Acme",
        url=f"https://example.test/{title}",
        description_clean=f"{title} description",
        required_skills=list(required),
        preferred_skills=list(preferred),
        first_seen_at=NOW - timedelta(days=1),
        last_seen_at=NOW,
        expires_at=NOW + timedelta(days=30),
        is_expired=expired,
        published_at=NOW - timedelta(days=2),
    )


async def test_export_writes_only_eligible_jobs(db_session: AsyncSession, tmp_path: Path) -> None:
    db_session.add_all(
        [
            _posting("Backend", required=["python"]),
            _posting("Frontend", preferred=["react"]),
            _posting("No skills"),
            _posting("Expired", required=["python"], expired=True),
        ]
    )
    await db_session.commit()

    out = tmp_path / "corpus.json"
    corpus = await export(db_session, out_path=out, force=False, now=NOW)

    assert sorted(job.title for job in corpus.jobs) == ["Backend", "Frontend"]
    assert [job.job_id for job in corpus.jobs] == sorted(job.job_id for job in corpus.jobs)
    assert corpus.metadata["active_jobs"] == 3
    assert corpus.metadata["excluded_no_skills"] == 1
    assert corpus.corpus_id == "corpus-20261201T120000Z"
    assert load_corpus(out) == corpus
    assert corpus.jobs[0].published_at is not None


async def test_export_refuses_to_overwrite(db_session: AsyncSession, tmp_path: Path) -> None:
    out = tmp_path / "corpus.json"
    out.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        await export(db_session, out_path=out, force=False, now=NOW)
    corpus = await export(db_session, out_path=out, force=True, now=NOW)
    assert corpus.jobs == ()


async def test_export_refuses_to_replace_a_labelled_corpus_even_with_force(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    out = tmp_path / "corpus.json"
    await export(db_session, out_path=out, force=False, now=NOW)
    before = out.read_bytes()
    (tmp_path / "labels.csv").write_text("profile_id,job_id,relevance" + chr(10), encoding="utf-8")
    with pytest.raises(FileExistsError, match="labels.csv"):
        await export(db_session, out_path=out, force=True, now=NOW)
    assert out.read_bytes() == before
