"""Corpus export: read-only, eligible jobs only, reproducible, never overwrites by accident."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import JobPosting
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from evaluation import export_corpus
from evaluation.dataset import load_corpus
from evaluation.export_corpus import EmptyCorpusError, export

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
TAXONOMY_VERSION = SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH).version


def _posting(
    title: str,
    *,
    required=(),
    preferred=(),
    expired=False,
    normalization_version: int = NORMALIZATION_VERSION,
    taxonomy_version: str | None = TAXONOMY_VERSION,
) -> JobPosting:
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
        normalization_version=normalization_version,
        taxonomy_version=taxonomy_version,
    )


async def _seed(session: AsyncSession, *postings: JobPosting) -> None:
    session.add_all(postings)
    await session.commit()


# --- eligibility -------------------------------------------------------------


async def test_export_writes_only_eligible_jobs(db_session: AsyncSession, tmp_path: Path) -> None:
    await _seed(
        db_session,
        _posting("Backend", required=["python"]),
        _posting("Frontend", preferred=["react"]),
        _posting("No skills"),
        _posting("Expired", required=["python"], expired=True),
        _posting("Unversioned", required=["python"], normalization_version=0),
        _posting("Old taxonomy", required=["python"], taxonomy_version="0000000000000000"),
        _posting("No taxonomy", required=["python"], taxonomy_version=None),
    )

    out = tmp_path / "corpus.json"
    corpus = await export(db_session, out_path=out, force=False, now=NOW)

    assert sorted(job.title for job in corpus.jobs) == ["Backend", "Frontend"]
    assert [job.job_id for job in corpus.jobs] == sorted(job.job_id for job in corpus.jobs)
    meta = corpus.metadata
    assert (meta["active_jobs"], meta["eligible_jobs"]) == (6, 2)
    assert (meta["excluded_stale_version"], meta["excluded_no_skills"]) == (3, 1)
    assert meta["normalization_version"] == NORMALIZATION_VERSION
    assert meta["taxonomy_version"] == TAXONOMY_VERSION
    assert corpus.corpus_id == "corpus-20261201T120000Z"
    assert load_corpus(out) == corpus
    assert corpus.jobs[0].published_at is not None


async def test_jobs_carry_stable_provider_identifiers(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]))
    corpus = await export(db_session, out_path=tmp_path / "corpus.json", force=False, now=NOW)

    [job] = corpus.jobs
    row = (await db_session.execute(select(JobPosting))).scalar_one()
    assert job.job_id == str(row.id)
    assert (job.source, job.external_id) == ("arbeitnow", "backend")


# --- reproducibility ---------------------------------------------------------


async def test_same_data_gives_the_same_fingerprint_and_jobs(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(
        db_session,
        _posting("Backend", required=["python", "fastapi"]),
        _posting("Data", required=["sql"]),
        _posting("Frontend", preferred=["react"]),
    )
    first = await export(db_session, out_path=tmp_path / "a.json", force=False, now=NOW)
    later = NOW + timedelta(hours=5)
    second = await export(db_session, out_path=tmp_path / "b.json", force=False, now=later)

    assert first.corpus_id != second.corpus_id  # export time differs
    assert first.fingerprint == second.fingerprint  # content does not
    assert first.fingerprint.startswith("sha256:") and len(first.fingerprint) == 7 + 64
    jobs_a = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))["jobs"]
    jobs_b = json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))["jobs"]
    assert jobs_a == jobs_b


async def test_any_job_change_changes_the_fingerprint(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]))
    before = await export(db_session, out_path=tmp_path / "a.json", force=False, now=NOW)

    row = (await db_session.execute(select(JobPosting))).scalar_one()
    row.description_clean = "Backend description, edited"
    await db_session.commit()
    after = await export(db_session, out_path=tmp_path / "b.json", force=False, now=NOW)

    assert before.fingerprint != after.fingerprint


async def test_export_only_reads(db_session: AsyncSession, tmp_path: Path) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]), _posting("No skills"))
    await export(db_session, out_path=tmp_path / "corpus.json", force=False, now=NOW)
    await db_session.rollback()  # nothing pending to keep

    count = await db_session.scalar(select(func.count()).select_from(JobPosting))
    assert count == 2
    assert not db_session.dirty and not db_session.new


# --- empty corpora -----------------------------------------------------------


async def test_empty_database_writes_nothing(db_session: AsyncSession, tmp_path: Path) -> None:
    out = tmp_path / "corpus.json"
    with pytest.raises(EmptyCorpusError, match="no eligible jobs") as info:
        await export(db_session, out_path=out, force=False, now=NOW)
    assert info.value.metadata["active_jobs"] == 0
    assert not out.exists()


async def test_only_stale_jobs_points_to_the_backfill(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(db_session, _posting("Old", required=["python"], normalization_version=0))
    with pytest.raises(EmptyCorpusError, match="renormalize_jobs") as info:
        await export(db_session, out_path=tmp_path / "corpus.json", force=False, now=NOW)
    assert info.value.metadata["excluded_stale_version"] == 1


async def test_empty_export_with_force_keeps_the_existing_corpus(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]))
    out = tmp_path / "corpus.json"
    await export(db_session, out_path=out, force=False, now=NOW)
    before = out.read_bytes()

    row = (await db_session.execute(select(JobPosting))).scalar_one()
    row.is_expired = True
    await db_session.commit()
    with pytest.raises(EmptyCorpusError):
        await export(db_session, out_path=out, force=True, now=NOW)
    assert out.read_bytes() == before


def test_cli_exit_codes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:
    async def empty(_out: Path, _force: bool):
        raise EmptyCorpusError(
            {"active_jobs": 0, "excluded_stale_version": 0, "excluded_no_skills": 0}
        )

    async def exists(_out: Path, _force: bool):
        raise FileExistsError("corpus.json exists")

    monkeypatch.setattr(export_corpus, "_run", empty)
    assert export_corpus.main(["--out", str(tmp_path / "c.json")]) == export_corpus.EXIT_EMPTY == 3
    monkeypatch.setattr(export_corpus, "_run", exists)
    assert export_corpus.main(["--out", str(tmp_path / "c.json")]) == export_corpus.EXIT_REFUSED
    assert "corpus.json exists" in capsys.readouterr().err


# --- overwrite protection ------------------------------------------------------


async def test_export_refuses_to_overwrite(db_session: AsyncSession, tmp_path: Path) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]))
    out = tmp_path / "corpus.json"
    out.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        await export(db_session, out_path=out, force=False, now=NOW)
    assert out.read_text(encoding="utf-8") == "{}"
    corpus = await export(db_session, out_path=out, force=True, now=NOW)
    assert [job.title for job in corpus.jobs] == ["Backend"]
    assert not (tmp_path / "corpus.json.tmp").exists()


async def test_export_refuses_to_replace_a_labelled_corpus_even_with_force(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    await _seed(db_session, _posting("Backend", required=["python"]))
    out = tmp_path / "corpus.json"
    await export(db_session, out_path=out, force=False, now=NOW)
    before = out.read_bytes()
    (tmp_path / "labels.csv").write_text("profile_id,job_id,relevance" + chr(10), encoding="utf-8")
    with pytest.raises(FileExistsError, match="labels.csv"):
        await export(db_session, out_path=out, force=True, now=NOW)
    assert out.read_bytes() == before
