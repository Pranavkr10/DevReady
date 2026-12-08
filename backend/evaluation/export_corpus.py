"""Freeze the current eligible jobs into ``evaluation/data/corpus.json``.

Run from the backend/ directory. Read-only: it only SELECTs, inside a READ
ONLY transaction on PostgreSQL::

    python -m evaluation.export_corpus                 # uses DATABASE_URL
    python -m evaluation.export_corpus --force         # replace an existing corpus

Eligible (the matching rule of plan section 2.4, without the embedding part,
which does not exist yet):

- ``is_expired = false``;
- ``normalization_version`` = the code's ``NORMALIZATION_VERSION`` and
  ``taxonomy_version`` = the current taxonomy's version, so the frozen skills
  are what the current code would extract (rows written before versioning are
  excluded until the reviewed backfill re-normalizes them);
- at least one required or preferred skill.

Jobs are written in ``job_id`` order, so every system receives the corpus in
the same order. The file records a content ``fingerprint`` (see
``evaluation.dataset.corpus_fingerprint``) that loading checks.

Labels refer to this corpus by job ID. Replacing it invalidates existing labels,
so an existing file is never overwritten without ``--force``, and never while a
``labels.csv`` sits next to it. An export with no eligible jobs writes nothing.

Exit codes: 0 written; 2 refused to overwrite; 3 no eligible jobs.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.job import JobPosting
from app.services.job_eligibility import has_current_versions, has_skills
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from evaluation.dataset import (
    CORPUS_FILE,
    DEFAULT_DATA_DIR,
    LABELS_FILE,
    Corpus,
    CorpusJob,
    write_corpus,
)

ELIGIBILITY = (
    "is_expired = false AND normalization_version = {normalization_version} "
    "AND taxonomy_version = '{taxonomy_version}' "
    "AND at least one required or preferred skill"
)

EXIT_REFUSED = 2
EXIT_EMPTY = 3


class EmptyCorpusError(ValueError):
    """No job is eligible; ``metadata`` holds the counts that explain why."""

    def __init__(self, metadata: dict[str, Any]) -> None:
        self.metadata = metadata
        super().__init__(
            f"no eligible jobs: {metadata['active_jobs']} active, "
            f"{metadata['excluded_stale_version']} with an older normalization or taxonomy "
            f"version, {metadata['excluded_no_skills']} without skills. Nothing was written. "
            "If most jobs are stale, run the reviewed backfill (scripts/renormalize_jobs.py) "
            "first."
        )


def _isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def build_corpus(
    rows: Iterable[JobPosting],
    *,
    exported_at: datetime,
    taxonomy_version: str,
    normalization_version: int = NORMALIZATION_VERSION,
) -> Corpus:
    """Pure: turn job rows into a corpus of the eligible ones (module docstring).

    Raises:
        EmptyCorpusError: no row is eligible.
    """
    if exported_at.tzinfo is None:
        raise ValueError("exported_at must be timezone-aware.")
    exported_at = exported_at.astimezone(UTC)
    jobs: list[CorpusJob] = []
    active = excluded_stale = excluded_no_skills = 0
    for row in rows:
        if row.is_expired:
            continue
        active += 1
        # The shared matchable-job rule (app.services.job_eligibility), counted per reason.
        if not has_current_versions(
            row, normalization_version=normalization_version, taxonomy_version=taxonomy_version
        ):
            excluded_stale += 1
            continue
        if not has_skills(row):
            excluded_no_skills += 1
            continue
        required = tuple(row.required_skills or ())
        preferred = tuple(row.preferred_skills or ())
        jobs.append(
            CorpusJob(
                job_id=str(row.id),
                source=row.source,
                external_id=row.external_id,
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
        "eligibility": ELIGIBILITY.format(
            normalization_version=normalization_version, taxonomy_version=taxonomy_version
        ),
        "normalization_version": normalization_version,
        "taxonomy_version": taxonomy_version,
        "active_jobs": active,
        "eligible_jobs": len(jobs),
        "excluded_stale_version": excluded_stale,
        "excluded_no_skills": excluded_no_skills,
    }
    if not jobs:
        raise EmptyCorpusError(metadata)
    return Corpus(
        corpus_id="corpus-" + exported_at.strftime("%Y%m%dT%H%M%SZ"),
        exported_at=exported_at,
        jobs=tuple(jobs),
        metadata=metadata,
    )


async def load_active_rows(session: AsyncSession) -> list[JobPosting]:
    """Active rows in id order, read in a READ ONLY transaction on PostgreSQL."""
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET TRANSACTION READ ONLY"))
    stmt = select(JobPosting).where(JobPosting.is_expired.is_(False)).order_by(JobPosting.id)
    return list((await session.execute(stmt)).scalars())


async def export(
    session: AsyncSession,
    *,
    out_path: Path,
    force: bool,
    now: datetime | None = None,
    taxonomy: SkillTaxonomy | None = None,
) -> Corpus:
    """Export the corpus to ``out_path``.

    Raises:
        FileExistsError: the file exists without ``force``, or labels refer to it.
        EmptyCorpusError: no eligible jobs; nothing is written.
    """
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
    taxonomy = taxonomy or SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)
    rows = await load_active_rows(session)
    corpus = build_corpus(
        rows, exported_at=now or datetime.now(UTC), taxonomy_version=taxonomy.version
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
        return EXIT_REFUSED
    except EmptyCorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_EMPTY
    meta = corpus.metadata
    print(
        f"wrote {corpus.corpus_id}: {meta['eligible_jobs']} eligible of "
        f"{meta['active_jobs']} active jobs ({meta['excluded_stale_version']} stale version, "
        f"{meta['excluded_no_skills']} without skills) -> {args.out}\n"
        f"fingerprint: {corpus.fingerprint}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
