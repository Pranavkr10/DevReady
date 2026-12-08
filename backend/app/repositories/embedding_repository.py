"""Reads and writes for ``job_embeddings``.

Selection: eligible jobs (``app.services.job_eligibility``) that have no row
for the current ``embedding_version``, or whose stored ``input_hash`` differs
from the hash of their current input text. Unchanged jobs are never selected.

Writes: ``upsert`` inserts or updates one row per (job, version) inside the
caller's transaction; the caller decides the transaction boundaries.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.embedding import JobEmbedding
from app.models.job import JobPosting
from app.services.embedding_text import job_input_text
from app.services.embeddings.version import input_hash
from app.services.job_eligibility import current_version_filters, has_skills

_STREAM_CHUNK = 500


@dataclass(frozen=True, slots=True)
class EmbeddingCandidate:
    """A job that needs (re-)embedding, with its current input text."""

    job_id: uuid.UUID
    input_text: str
    input_hash: str


@dataclass(frozen=True, slots=True)
class CandidateSelection:
    candidates: tuple[EmbeddingCandidate, ...]
    up_to_date: int
    """Eligible jobs skipped because their row already matches (counted while scanning)."""
    more_pending: bool
    """More jobs need embedding than ``limit`` allowed; the next run continues."""


@dataclass(frozen=True, slots=True)
class EmbeddingRecord:
    """One computed embedding, ready to be written."""

    job_id: uuid.UUID
    input_hash: str
    dim: int
    window_count: int
    windows_truncated: bool
    token_count: int
    vector: bytes


class EmbeddingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def select_candidates(
        self,
        *,
        embedding_version: str,
        normalization_version: int,
        taxonomy_version: str,
        limit: int,
    ) -> CandidateSelection:
        """Up to ``limit`` jobs needing embedding, newest first (``published_at``, then id)."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        stmt = (
            select(
                JobPosting.id,
                JobPosting.title,
                JobPosting.required_skills,
                JobPosting.preferred_skills,
                JobPosting.description_clean,
                JobPosting.is_expired,
                JobPosting.normalization_version,
                JobPosting.taxonomy_version,
                JobEmbedding.input_hash,
            )
            .outerjoin(
                JobEmbedding,
                and_(
                    JobEmbedding.job_id == JobPosting.id,
                    JobEmbedding.embedding_version == embedding_version,
                ),
            )
            .where(
                *current_version_filters(
                    normalization_version=normalization_version,
                    taxonomy_version=taxonomy_version,
                )
            )
            .order_by(JobPosting.published_at.desc().nulls_last(), JobPosting.id)
            .execution_options(yield_per=_STREAM_CHUNK)
        )
        candidates: list[EmbeddingCandidate] = []
        up_to_date = 0
        more_pending = False
        result = await self._session.stream(stmt)
        try:
            async for row in result:
                if not has_skills(row):
                    continue
                text = job_input_text(
                    title=row.title,
                    required_skills=row.required_skills or (),
                    preferred_skills=row.preferred_skills or (),
                    description=row.description_clean or "",
                )
                digest = input_hash(text, version=embedding_version)
                if row.input_hash == digest:
                    up_to_date += 1
                    continue
                if len(candidates) == limit:
                    more_pending = True
                    break
                candidates.append(
                    EmbeddingCandidate(job_id=row.id, input_text=text, input_hash=digest)
                )
        finally:
            await result.close()
        return CandidateSelection(
            candidates=tuple(candidates), up_to_date=up_to_date, more_pending=more_pending
        )

    async def upsert(
        self, records: Sequence[EmbeddingRecord], *, embedding_version: str, now: datetime
    ) -> None:
        """Insert or update one row per (job, version). Runs in the caller's transaction."""
        if not records:
            return
        job_ids = [record.job_id for record in records]
        existing = {
            row.job_id: row
            for row in (
                await self._session.execute(
                    select(JobEmbedding).where(
                        JobEmbedding.job_id.in_(job_ids),
                        JobEmbedding.embedding_version == embedding_version,
                    )
                )
            ).scalars()
        }
        for record in records:
            row = existing.get(record.job_id)
            if row is None:
                row = JobEmbedding(
                    job_id=record.job_id,
                    embedding_version=embedding_version,
                    created_at=now,
                )
                self._session.add(row)
            row.input_hash = record.input_hash
            row.dim = record.dim
            row.window_count = record.window_count
            row.windows_truncated = record.windows_truncated
            row.token_count = record.token_count
            row.vector = record.vector
            row.updated_at = now
        await self._session.flush()
