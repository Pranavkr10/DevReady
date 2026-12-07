"""Repository layer for persisted job postings."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import JobPosting


@dataclass(frozen=True, slots=True)
class NormalizedJobRecord:
    """Normalized job payload ready for persistence."""

    external_id: str
    source: str
    content_hash: str
    title: str
    company: str
    location: str | None
    is_remote: bool
    employment_types: list[str]
    description_raw: str
    description_clean: str
    url: str
    source_url: str | None
    tags: list[str]
    required_skills: list[str]
    preferred_skills: list[str]
    salary_min: float | None
    salary_max: float | None
    published_at: datetime | None
    # Provenance stamped on the row (migration 0005). The defaults mark a record
    # built outside normalize_raw_job as unversioned (stale).
    provider_remote: bool | None = None
    normalization_version: int = 0
    taxonomy_version: str | None = None


@dataclass(frozen=True, slots=True)
class UpsertCounts:
    """How a batch upsert classified its records.

    - ``inserted``: new rows.
    - ``refreshed``: existing rows matched by (source, external_id) and rewritten.
    - ``content_changed``: the subset of ``refreshed`` whose content hash changed.
    - ``reposts_merged``: records folded into an existing row with the same
      content hash (a re-post under a new id), plus content-hash repeats within
      the batch.
    """

    inserted: int
    refreshed: int
    content_changed: int = 0
    reposts_merged: int = 0


_WHITESPACE_RE = re.compile(r"\s+")


def compute_content_hash(
    *,
    company: str,
    title: str,
    location: str | None,
    description_clean: str,
) -> str:
    """Return a stable SHA-256 fingerprint of a posting's normalized content.

    Case and whitespace are ignored so cosmetic re-posts hash identically.
    """
    parts = [company, title, location or "", description_clean]
    normalized = "|".join(_WHITESPACE_RE.sub(" ", p).strip().lower() for p in parts)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _is_hash_dedupable(record: NormalizedJobRecord) -> bool:
    # Without a description, company+title+location alone is too weak a signal
    # (e.g. many "Software Engineer" roles at one company), so don't merge on it.
    return bool(record.description_clean.strip())


# Country names as they appear in provider locations ("München, Bayern,
# Deutschland", "Zürich, Schweiz"). A location filter for any name in a group
# matches all of them. City-only locations ("Berlin") are not mapped to a
# country yet.
COUNTRY_SYNONYMS: tuple[frozenset[str], ...] = (
    frozenset({"germany", "deutschland"}),
    frozenset({"switzerland", "schweiz", "suisse", "svizzera"}),
    frozenset({"netherlands", "nederland", "holland"}),
    frozenset({"austria", "österreich", "oesterreich"}),
)


def location_terms(location: str) -> list[str]:
    """The search terms for a location filter: the input plus its country synonyms."""
    cleaned = location.strip()
    key = cleaned.casefold()
    for group in COUNTRY_SYNONYMS:
        if key in group:
            return [cleaned, *sorted(term for term in group if term != key)]
    return [cleaned]


class JobRepository:
    """Encapsulates SQLAlchemy persistence for JobPosting records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_batch(
        self,
        records: Sequence[NormalizedJobRecord],
        *,
        now: datetime,
        ttl_days: int = 30,
    ) -> UpsertCounts:
        """Insert or update normalized job postings with two-level deduplication.

        1. Identity: (source, external_id) matches an existing row -> update it.
        2. Content: otherwise, a row with the same ``content_hash`` (a re-post
           under a new id, or the same listing mirrored by another source) is
           refreshed instead of inserting a duplicate. The original row keeps
           its id, source, external_id and first_seen_at.

        Postings are never deleted here; staleness is handled by expiration.
        """
        if not records:
            return UpsertCounts(inserted=0, refreshed=0)

        now_utc = _ensure_utc(now)
        expires_at = now_utc + timedelta(days=ttl_days)

        # Deduplicate within the incoming batch: by identity first (latest wins),
        # then by content hash (first occurrence wins).
        by_key: dict[tuple[str, str], NormalizedJobRecord] = {}
        for record in records:
            by_key[(record.source, record.external_id)] = record

        deduped: list[NormalizedJobRecord] = []
        batch_hashes: set[str] = set()
        merged = 0
        for record in by_key.values():
            if _is_hash_dedupable(record):
                if record.content_hash in batch_hashes:
                    merged += 1
                    continue
                batch_hashes.add(record.content_hash)
            deduped.append(record)

        keys_by_source: dict[str, list[str]] = {}
        for record in deduped:
            keys_by_source.setdefault(record.source, []).append(record.external_id)

        existing_by_key: dict[tuple[str, str], JobPosting] = {}
        for source, external_ids in keys_by_source.items():
            stmt = select(JobPosting).where(
                JobPosting.source == source,
                JobPosting.external_id.in_(external_ids),
            )
            for row in (await self._session.execute(stmt)).scalars():
                existing_by_key[(row.source, row.external_id)] = row

        unmatched_hashes = [
            r.content_hash
            for r in deduped
            if (r.source, r.external_id) not in existing_by_key and _is_hash_dedupable(r)
        ]
        existing_by_hash: dict[str, JobPosting] = {}
        if unmatched_hashes:
            stmt = (
                select(JobPosting)
                .where(JobPosting.content_hash.in_(unmatched_hashes))
                .order_by(JobPosting.last_seen_at.desc())
            )
            for row in (await self._session.execute(stmt)).scalars():
                # Most recently seen row wins if several share a hash.
                existing_by_hash.setdefault(row.content_hash, row)

        inserted = 0
        refreshed = 0
        content_changed = 0
        touched_ids: set[uuid.UUID] = set()

        for record in deduped:
            existing = existing_by_key.get((record.source, record.external_id))
            if existing is not None:
                if existing.content_hash != record.content_hash:
                    content_changed += 1
                _apply_record(existing, record, now_utc=now_utc, expires_at=expires_at)
                touched_ids.add(existing.id)
                refreshed += 1
                continue

            duplicate = (
                existing_by_hash.get(record.content_hash) if _is_hash_dedupable(record) else None
            )
            if duplicate is not None:
                if duplicate.id not in touched_ids:
                    _apply_record(duplicate, record, now_utc=now_utc, expires_at=expires_at)
                    touched_ids.add(duplicate.id)
                merged += 1
                continue

            self._session.add(
                JobPosting(
                    external_id=record.external_id,
                    source=record.source,
                    content_hash=record.content_hash,
                    title=record.title,
                    company=record.company,
                    location=record.location,
                    is_remote=record.is_remote,
                    employment_types=list(record.employment_types),
                    description_raw=record.description_raw,
                    description_clean=record.description_clean,
                    url=record.url,
                    source_url=record.source_url,
                    tags=list(record.tags),
                    required_skills=list(record.required_skills),
                    preferred_skills=list(record.preferred_skills),
                    salary_min=record.salary_min,
                    salary_max=record.salary_max,
                    published_at=record.published_at,
                    provider_remote=record.provider_remote,
                    normalization_version=record.normalization_version,
                    taxonomy_version=record.taxonomy_version,
                    normalized_at=now_utc,
                    first_seen_at=now_utc,
                    last_seen_at=now_utc,
                    expires_at=expires_at,
                    is_expired=False,
                )
            )
            inserted += 1

        await self._session.flush()
        return UpsertCounts(
            inserted=inserted,
            refreshed=refreshed,
            content_changed=content_changed,
            reposts_merged=merged,
        )

    async def mark_expired_postings(self, *, now: datetime) -> int:
        """Mark postings past expires_at as expired without deleting them."""
        now_utc = _ensure_utc(now)
        stmt = select(JobPosting).where(
            JobPosting.is_expired.is_(False),
            JobPosting.expires_at <= now_utc,
        )
        result = await self._session.execute(stmt)
        rows = list(result.scalars())
        for row in rows:
            row.is_expired = True
        await self._session.flush()
        return len(rows)

    async def list_postings(
        self,
        *,
        include_expired: bool = False,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[JobPosting], int]:
        """List stored job postings with optional filters and total count."""
        filters = []
        if not include_expired:
            filters.append(JobPosting.is_expired.is_(False))
        if remote is not None:
            filters.append(JobPosting.is_remote.is_(remote))
        if location and location.strip():
            filters.append(
                or_(*(JobPosting.location.ilike(f"%{term}%") for term in location_terms(location)))
            )
        if keyword and keyword.strip():
            kw_pattern = f"%{keyword.strip()}%"
            filters.append(
                or_(
                    JobPosting.title.ilike(kw_pattern),
                    JobPosting.company.ilike(kw_pattern),
                    JobPosting.description_clean.ilike(kw_pattern),
                )
            )

        count_stmt = select(func.count()).select_from(JobPosting).where(*filters)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(JobPosting)
            .where(*filters)
            .order_by(JobPosting.last_seen_at.desc(), JobPosting.title.asc())
            .offset(offset)
            .limit(limit)
        )
        rows = list((await self._session.execute(stmt)).scalars())
        return rows, total

    async def list_active_postings(self, *, limit: int = 200) -> list[JobPosting]:
        """Fetch active (non-expired) job postings for matching."""
        stmt = (
            select(JobPosting)
            .where(JobPosting.is_expired.is_(False))
            .order_by(JobPosting.last_seen_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def get_by_id(self, job_id: uuid.UUID) -> JobPosting | None:
        """Fetch a single job posting by primary key."""
        stmt = select(JobPosting).where(JobPosting.id == job_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()


def _apply_record(
    row: JobPosting,
    record: NormalizedJobRecord,
    *,
    now_utc: datetime,
    expires_at: datetime,
) -> None:
    """Refresh a stored row from a freshly fetched record.

    Identity (id, source, external_id) and first_seen_at are preserved.
    """
    row.content_hash = record.content_hash
    row.title = record.title
    row.company = record.company
    row.location = record.location
    row.is_remote = record.is_remote
    row.employment_types = list(record.employment_types)
    row.description_raw = record.description_raw
    row.description_clean = record.description_clean
    row.url = record.url
    row.source_url = record.source_url
    row.tags = list(record.tags)
    row.required_skills = list(record.required_skills)
    row.preferred_skills = list(record.preferred_skills)
    row.salary_min = record.salary_min
    row.salary_max = record.salary_max
    row.published_at = record.published_at
    row.provider_remote = record.provider_remote
    row.normalization_version = record.normalization_version
    row.taxonomy_version = record.taxonomy_version
    row.normalized_at = now_utc
    row.last_seen_at = now_utc
    row.expires_at = expires_at
    row.is_expired = False


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
