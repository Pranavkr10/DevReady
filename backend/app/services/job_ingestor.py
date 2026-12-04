"""Job ingestion service for normalizing, extracting skills, and persisting jobs."""

from __future__ import annotations

import hashlib
import html
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.job_api_client import JobAPIClient, RawJobPosting
from app.core.exceptions import ExternalAPIError
from app.repositories.job_repository import (
    JobRepository,
    NormalizedJobRecord,
    compute_content_hash,
)
from app.services.skill_extractor import extract_skills
from app.services.taxonomy import SkillTaxonomy

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_BLOCK_TAGS = frozenset({"p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr"})
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_PREFERRED_CUE_RE = re.compile(
    r"\b(nice to have|nice-to-have|preferred|bonus|plus|desirable|optional|"
    r"good to have|advantageous)\b",
    re.IGNORECASE,
)
_REQUIRED_CUE_RE = re.compile(
    r"\b(required|requirements|must have|must-have|essential|qualifications|"
    r"what you bring|you have|core skills|minimum qualifications)\b",
    re.IGNORECASE,
)

_EMPLOYMENT_TYPE_MAP: dict[str, str] = {
    "full time": "Full-time",
    "full-time": "Full-time",
    "fulltime": "Full-time",
    "part time": "Part-time",
    "part-time": "Part-time",
    "parttime": "Part-time",
    "contract": "Contract",
    "contractor": "Contract",
    "freelance": "Freelance",
    "internship": "Internship",
    "intern": "Internship",
    "temporary": "Temporary",
}


class _HTMLTextExtractor(HTMLParser):
    """Lightweight HTML-to-text converter preserving block-level line breaks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        self._parts.append(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self._parts.append(html.unescape(f"&#{name};"))

    def get_text(self) -> str:
        return "".join(self._parts)


@dataclass(frozen=True, slots=True)
class JobSyncResult:
    """Summary returned by a manual or scheduled job synchronization run."""

    source: str
    pages_fetched: int
    fetched_count: int
    inserted_count: int
    updated_count: int
    expired_count: int
    duplicate_count: int = 0
    partial_failure: bool = False
    errors: tuple[str, ...] = field(default_factory=tuple)


def clean_html_text(raw_html: str) -> str:
    """Strip HTML markup and normalize whitespace without inventing text."""
    if not raw_html or not raw_html.strip():
        return ""

    parser = _HTMLTextExtractor()
    parser.feed(raw_html)
    parser.close()
    text = html.unescape(parser.get_text())

    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(lines)
    joined = _MULTI_NEWLINE_RE.sub("\n\n", joined)
    return joined.strip()


def normalize_employment_types(raw_types: list[str]) -> list[str]:
    """Normalize and deduplicate employment type labels."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_types:
        cleaned = _MULTI_SPACE_RE.sub(" ", raw.strip())
        if not cleaned:
            continue
        canonical = _EMPLOYMENT_TYPE_MAP.get(cleaned.lower(), cleaned)
        key = canonical.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(canonical)
    return normalized


def extract_job_skills(
    *,
    title: str,
    description_clean: str,
    tags: list[str],
    taxonomy: SkillTaxonomy,
) -> tuple[list[str], list[str]]:
    """Extract sorted (required_skills, preferred_skills) deterministically.

    Lines under preferred/bonus cues classify extracted skills as preferred unless
    they also appear in title, tags, or required/general description sections.
    """
    required_set: set[str] = set()
    preferred_set: set[str] = set()

    if title:
        required_set.update(extract_skills(title, taxonomy))

    for tag in tags:
        resolved = taxonomy.resolve(tag)
        if resolved is not None:
            required_set.add(resolved)
        else:
            required_set.update(extract_skills(tag, taxonomy))

    if description_clean:
        in_preferred_section = False
        for line in description_clean.splitlines():
            stripped = line.strip()
            if not stripped:
                continue

            has_preferred_cue = bool(_PREFERRED_CUE_RE.search(stripped))
            has_required_cue = bool(_REQUIRED_CUE_RE.search(stripped))

            # Short heading lines switch section state for following bullet points.
            if len(stripped) <= 60 and (has_preferred_cue or has_required_cue):
                in_preferred_section = has_preferred_cue and not has_required_cue

            line_skills = extract_skills(stripped, taxonomy)
            if has_preferred_cue or (in_preferred_section and not has_required_cue):
                preferred_set.update(line_skills)
            else:
                required_set.update(line_skills)

    # Required skills take precedence if mentioned in both sections.
    preferred_only = sorted(preferred_set - required_set)
    return sorted(required_set), preferred_only


def normalize_raw_job(
    posting: RawJobPosting,
    taxonomy: SkillTaxonomy,
) -> NormalizedJobRecord:
    """Normalize a provider RawJobPosting into a database-ready record."""
    title = _MULTI_SPACE_RE.sub(" ", (posting.title or "").strip()) or "Untitled Role"
    company = _MULTI_SPACE_RE.sub(" ", (posting.company or "").strip()) or "Unknown"
    location = _MULTI_SPACE_RE.sub(" ", posting.location.strip()) if posting.location else None
    if location == "":
        location = None

    description_raw = posting.description or ""
    description_clean = clean_html_text(description_raw)
    employment_types = normalize_employment_types(posting.job_types)
    tags = [_MULTI_SPACE_RE.sub(" ", t.strip()) for t in posting.tags if t and t.strip()]

    external_id = (posting.external_id or "").strip()
    if not external_id:
        digest = hashlib.sha256(
            f"{posting.source}|{posting.url}|{title}|{company}".encode()
        ).hexdigest()[:32]
        external_id = f"hash-{digest}"

    required_skills, preferred_skills = extract_job_skills(
        title=title,
        description_clean=description_clean,
        tags=tags,
        taxonomy=taxonomy,
    )

    return NormalizedJobRecord(
        external_id=external_id,
        source=(posting.source or "unknown").strip().lower(),
        content_hash=compute_content_hash(
            company=company,
            title=title,
            location=location,
            description_clean=description_clean,
        ),
        title=title,
        company=company,
        location=location,
        is_remote=bool(posting.remote) if posting.remote is not None else False,
        employment_types=employment_types,
        description_raw=description_raw,
        description_clean=description_clean,
        url=posting.url,
        source_url=posting.source_url,
        tags=tags,
        required_skills=required_skills,
        preferred_skills=preferred_skills,
        salary_min=posting.salary_min,
        salary_max=posting.salary_max,
        published_at=_parse_iso_datetime(posting.published_at),
    )


class JobIngestor:
    """Orchestrates paginated job ingestion, normalization, and DB transactions."""

    def __init__(
        self,
        *,
        job_client: JobAPIClient,
        session: AsyncSession,
        taxonomy: SkillTaxonomy,
        ttl_days: int = 30,
    ) -> None:
        if ttl_days < 1:
            raise ValueError("ttl_days must be >= 1.")
        self._job_client = job_client
        self._session = session
        self._repo = JobRepository(session)
        self._taxonomy = taxonomy
        self._ttl_days = ttl_days

    async def sync_jobs(
        self,
        *,
        max_pages: int = 3,
        start_page: int = 1,
        keyword: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
        now: datetime | None = None,
    ) -> JobSyncResult:
        """Fetch pages from the job API and persist them transactionally.

        Each page is committed in its own transaction so partial API failures on
        later pages do not discard already-ingested pages. If the very first page
        fails with ExternalAPIError, the error propagates cleanly.
        """
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1.")
        if start_page < 1:
            raise ValueError("start_page must be >= 1.")

        sync_now = _ensure_utc(now) if now is not None else datetime.now(UTC)
        current_page: int | None = start_page
        pages_fetched = 0
        fetched_count = 0
        inserted_count = 0
        updated_count = 0
        duplicate_count = 0
        errors: list[str] = []
        source_name = "arbeitnow"

        while current_page is not None and pages_fetched < max_pages:
            try:
                page_result = await self._job_client.fetch_page(
                    page=current_page,
                    keyword=keyword,
                    location=location,
                    remote=remote,
                )
            except ExternalAPIError as exc:
                if pages_fetched == 0:
                    raise
                errors.append(f"Page {current_page} failed: {exc}")
                break

            source_name = page_result.source or source_name
            normalized_records = [
                normalize_raw_job(item, self._taxonomy) for item in page_result.items
            ]

            async with self._transaction():
                counts = await self._repo.upsert_batch(
                    normalized_records,
                    now=sync_now,
                    ttl_days=self._ttl_days,
                )

            pages_fetched += 1
            fetched_count += len(normalized_records)
            inserted_count += counts.inserted
            updated_count += counts.updated
            duplicate_count += counts.duplicates_merged

            if not page_result.has_next:
                break
            current_page = page_result.next_page

        async with self._transaction():
            expired_count = await self._repo.mark_expired_postings(now=sync_now)

        return JobSyncResult(
            source=source_name,
            pages_fetched=pages_fetched,
            fetched_count=fetched_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            expired_count=expired_count,
            duplicate_count=duplicate_count,
            partial_failure=bool(errors),
            errors=tuple(errors),
        )

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self._session.in_transaction():
            async with self._session.begin_nested():
                yield
        else:
            async with self._session.begin():
                yield


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return _ensure_utc(parsed)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
