"""Freeze the current eligible jobs into ``evaluation/data/corpus.json``.

Run from the backend/ directory (read-only: it only SELECTs)::

    python -m evaluation.export_corpus                 # uses DATABASE_URL
    python -m evaluation.export_corpus --force         # replace an existing corpus

Eligible = active (``is_expired = false``) with at least one required or
preferred skill, the agreed matching rule. Jobs are written in ``job_id`` order,
so every system receives the corpus in the same order.

Labels refer to this corpus by job ID. Replacing it invalidates existing labels,
so an existing file is never overwritten without ``--force``.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.job import JobPosting
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH
from evaluation.dataset import (
    CORPUS_FILE,
    DEFAULT_DATA_DIR,
    LABELS_FILE,
    Corpus,
    CorpusJob,
    write_corpus,
)


def _file_sha256_prefix(path: Path, length: int = 16) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:length]


def _isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def build_corpus(
    rows: Iterable[JobPosting], *, exported_at: datetime, taxonomy_path: Path
) -> Corpus:
    """Pure: turn active job rows into a corpus, excluding jobs without skills."""
    if exported_at.tzinfo is None:
        raise ValueError("exported_at must be timezone-aware.")
    exported_at = exported_at.astimezone(UTC)
    jobs: list[CorpusJob] = []
    active = 0
    excluded_no_skills = 0
    for row in rows:
        if row.is_expired:
            continue
        active += 1
        required = tuple(row.required_skills or ())
        preferred = tuple(row.preferred_skills or ())
        if not required and not preferred:
            excluded_no_skills += 1
            continue
        jobs.append(
            CorpusJob(
                job_id=str(row.id),
                title=row.title,
                company=row.company,
                location=row.location,
                is_remote=row.is_remote,
                url=row.url,
                description_clean=row.description_clean,
                required_skills=required,
                preferred_skills=preferred,
                content_hash=row.content_hash,
                published_at=_isoformat(row.published_at),
            )
        )
    jobs.sort(key=lambda job: job.job_id)
    metadata: dict[str, Any] = {
        "eligibility": "is_expired = false AND at least one required or preferred skill",
        "active_jobs": active,
        "eligible_jobs": len(jobs),
        "excluded_no_skills": excluded_no_skills,
        "taxonomy_file_sha256_16": _file_sha256_prefix(taxonomy_path),
    }
    return Corpus(
        corpus_id="corpus-" + exported_at.strftime("%Y%m%dT%H%M%SZ"),
        exported_at=exported_at,
        jobs=tuple(jobs),
        metadata=metadata,
    )


async def load_active_rows(session: AsyncSession) -> list[JobPosting]:
    stmt = select(JobPosting).where(JobPosting.is_expired.is_(False)).order_by(JobPosting.id)
    return list((await session.execute(stmt)).scalars())


async def export(
    session: AsyncSession, *, out_path: Path, force: bool, now: datetime | None = None
) -> Corpus:
    if out_path.exists() and not force:
        raise FileExistsError(
            f"{out_path} exists. Labels refer to it; pass --force only if you mean to replace it."
        )
    labels_path = out_path.parent / LABELS_FILE
    if out_path.exists() and labels_path.exists():
        raise FileExistsError(
            f"{labels_path} refers to the current corpus. Move it (and the profiles' results) "
            "to an archive folder before replacing the corpus, even with --force."
        )
    rows = await load_active_rows(session)
    corpus = build_corpus(
        rows, exported_at=now or datetime.now(UTC), taxonomy_path=DEFAULT_TAXONOMY_PATH
    )
    write_corpus(corpus, out_path, overwrite=force)
    return corpus


async def _run(out_path: Path, force: bool) -> Corpus:
    from app.core.config import settings
    from app.core.database import create_db_engine

    engine = create_db_engine(settings.DATABASE_URL.get_secret_value())
    try:
        factory = async_sessionmaker(bind=engine, expire_on_commit=False)
        async with factory() as session:
            return await export(session, out_path=out_path, force=force)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_DATA_DIR / CORPUS_FILE, help="output corpus file"
    )
    parser.add_argument("--force", action="store_true", help="replace an existing corpus")
    args = parser.parse_args(argv)
    try:
        corpus = asyncio.run(_run(args.out, args.force))
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    meta = corpus.metadata
    print(
        f"wrote {corpus.corpus_id}: {meta['eligible_jobs']} eligible of "
        f"{meta['active_jobs']} active jobs ({meta['excluded_no_skills']} without skills) "
        f"-> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
