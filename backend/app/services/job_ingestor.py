"""Job ingestion service for normalizing, extracting skills, and persisting jobs."""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.job_api_client import JobAPIClient, RawJobPosting
from app.core.exceptions import APIRateLimitError
from app.repositories.job_repository import (
    JobRepository,
    NormalizedJobRecord,
    compute_content_hash,
)
from app.services.skill_extractor import extract_skills
from app.services.taxonomy import SkillTaxonomy

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from app.services.sync_lock import LockHandle

logger = logging.getLogger(__name__)

# Bump when normalize_raw_job changes what it writes, so stored rows can be
# found and re-normalized (job_postings.normalization_version; 0 = unversioned).
NORMALIZATION_VERSION = 1

_ERROR_MESSAGE_MAX_CHARS = 500

_BLOCK_TAGS = frozenset(
    {"p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}
)
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
# "&lt;p", "&lt;/em", "&amp;lt;a" ... : markup that was entity-escaped by the source.
_ESCAPED_TAG_RE = re.compile(r"&(?:amp;)*lt;\s*/?\s*[a-z!]", re.IGNORECASE)
_HYBRID_RE = re.compile(
    r"\bhybri(?:d|de)\b"
    r"|\bremote[-\s]?option(?:en)?\b"
    r"|\bflexible\s+remote\b"
    r"|\b(?:partially|partly|teilweise)\s+remote\b"
    r"|\bremote[-\s]?m(?:ö|oe)glich"
    r"|\bmobiles\s+arbeiten\b"
    r"|\b\d+\s*(?:days?|tage)\s+(?:remote|home[-\s]?office)\b",
    re.IGNORECASE,
)
_REMOTE_RE = re.compile(
    r"\bremote\b|\bhome[-\s]?office\b|\bwork\s+from\s+home\b|\bwfh\b",
    re.IGNORECASE,
)
_ANYWHERE_LOCATION_RE = re.compile(r"^\s*anywhere\b", re.IGNORECASE)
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
    """Lightweight HTML-to-text converter preserving block-level line breaks.

    ``convert_charrefs=True``: the parser decodes entities in text itself, so the
    output is never unescaped a second time (which used to turn escaped markup
    back into tags after parsing).
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


SyncOutcome = Literal["feed_end_reached", "cap_reached", "rate_limited", "partial_failure"]
Sleeper = Callable[[float], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class SyncError:
    """One failure recorded during a sync run."""

    page: int | None
    """The page being fetched or written; None for the expiry step."""
    type: str
    """Exception class name, e.g. 'APIRateLimitError' or 'OperationalError'."""
    message: str


@dataclass(frozen=True, slots=True)
class JobSyncResult:
    """Summary of one sync run. The feed changes while it is read, so even a
    ``feed_end_reached`` run is "N pages / M unique jobs fetched", never a
    complete mirror.

    Invariant: ``raw_items_fetched == unique_jobs + duplicates_skipped``. A
    page whose items fail to normalize counts in ``pages_fetched`` but not in
    the item counts.
    ``inserted + refreshed + reposts_merged`` equals ``unique_jobs`` minus any
    unique jobs on a page whose write failed.
    """

    source: str
    outcome: SyncOutcome
    pages_fetched: int
    raw_items_fetched: int
    """Every item the provider returned, repeats included."""
    unique_jobs: int
    """Distinct (source, external_id) keys in this run."""
    duplicates_skipped: int
    """Repeats of a key already seen in this run (same page or an earlier page)."""
    inserted: int
    refreshed: int
    """Existing rows matched by (source, external_id) and rewritten."""
    content_changed: int
    """The subset of ``refreshed`` whose content hash changed."""
    reposts_merged: int
    """Jobs folded into an existing row with the same content hash (re-posts)."""
    expired: int
    cap_reached: bool
    """``max_pages`` pages were fetched and the provider still offered another."""
    rate_limited: bool
    truncated: bool
    """The run stopped before the feed end (cap, 429, error) or started after page 1."""
    partial_failure: bool
    """A page fetch, normalization, a page write or the expiry step failed, or
    an empty page still linked to a next one. A 429 alone does not count: it
    sets ``rate_limited`` and ``truncated`` instead."""
    lock_lost: bool = False
    """The sync lock was presumed lost (heartbeat) and the run stopped early."""
    errors: tuple[SyncError, ...] = field(default_factory=tuple)


def clean_html_text(raw_html: str) -> str:
    """Strip HTML markup and normalize whitespace without inventing text.

    Order matters:
    1. detect entity-escaped markup (``&lt;p&gt;``, also double-escaped);
    2. unescape it so it becomes real markup;
    3. parse the HTML;
    4. extract the text (entities in text are decoded by the parser);
    5. normalize whitespace.

    Trade-off: a description that deliberately shows escaped markup as text
    (e.g. "use the &lt;div&gt; element") loses that snippet.
    """
    if not raw_html or not raw_html.strip():
        return ""

    parser = _HTMLTextExtractor()
    parser.feed(_unescape_encoded_markup(raw_html))
    parser.close()
    text = parser.get_text()

    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(lines)
    joined = _MULTI_NEWLINE_RE.sub("\n\n", joined)
    return joined.strip()


def _unescape_encoded_markup(raw_html: str) -> str:
    """Turn entity-escaped HTML into real HTML before parsing (up to 3 levels)."""
    text = raw_html
    for _ in range(3):
        if not _ESCAPED_TAG_RE.search(text):
            break
        text = html.unescape(text)
    return text


def infer_is_remote(
    *,
    provider_remote: bool | None,
    title: str,
    location: str | None,
    tags: list[str],
) -> bool:
    """Whether a listing is fully remote.

    Precedence:
    1. Hybrid or flexible wording in the title or location -> False, even when
       the provider says remote=True ("Remote-Option" is hybrid, not remote).
    2. Provider flag True -> True.
    3. A "Remote" tag, or remote wording in the title or location ("remote",
       "home office", "work from home"), or a location starting with "Anywhere"
       -> True.
    4. Otherwise False. Descriptions are not used: they mention remote work in
       benefits text far too often.
    """
    listing = f"{title}\n{location or ''}"
    if _HYBRID_RE.search(listing):
        return False
    if provider_remote:
        return True
    if any(tag.strip().casefold() == "remote" for tag in tags):
        return True
    if _REMOTE_RE.search(listing):
        return True
    return bool(location and _ANYWHERE_LOCATION_RE.search(location))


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
        is_remote=infer_is_remote(
            provider_remote=posting.remote,
            title=title,
            location=location,
            tags=tags,
        ),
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
        provider_remote=posting.remote,
        normalization_version=NORMALIZATION_VERSION,
        taxonomy_version=taxonomy.version,
    )


class JobIngestor:
    """Orchestrates paginated job ingestion, normalization, and DB transactions.

    ``page_delay_seconds`` and ``sleep`` set the spacing between page requests.
    The default of 0 keeps the service free of hidden configuration: callers
    pass ``settings.JOB_SYNC_PAGE_DELAY_SECONDS``; tests pass a no-op sleeper.
    """

    def __init__(
        self,
        *,
        job_client: JobAPIClient,
        session: AsyncSession,
        taxonomy: SkillTaxonomy,
        ttl_days: int = 30,
        page_delay_seconds: float = 0.0,
        sleep: Sleeper = asyncio.sleep,
    ) -> None:
        if ttl_days < 1:
            raise ValueError("ttl_days must be >= 1.")
        if page_delay_seconds < 0:
            raise ValueError("page_delay_seconds must be >= 0.")
        self._job_client = job_client
        self._session = session
        self._repo = JobRepository(session)
        self._taxonomy = taxonomy
        self._ttl_days = ttl_days
        self._page_delay = page_delay_seconds
        self._sleep = sleep

    async def sync_jobs(
        self,
        *,
        max_pages: int,
        start_page: int = 1,
        now: datetime | None = None,
        lock: LockHandle | None = None,
    ) -> JobSyncResult:
        """Fetch pages by following ``links.next`` and persist them page by page.

        A sync always ingests the complete feed; filtering belongs to reads.

        Stops when ``links.next`` is null (feed end), when a page is empty
        (feed end if ``links.next`` is null too; otherwise recorded as
        ``EmptyPageWithNext``, a partial failure, and ``truncated``), when
        ``max_pages`` pages were fetched while another exists (cap), on a 429
        (rate limited, never retried) or on any other failure (partial).

        Each page is written in its own transaction, so a failure keeps the
        pages already written. Run-level de-duplication: the first occurrence
        of a (source, external_id) across pages is written and later repeats
        are skipped; within one page the last occurrence wins.

        Expiry runs after every run that started, whatever stopped it; a
        failing expiry is recorded, not raised. Only cancellation skips it:
        expiry needs 30 days unseen, so the next run loses nothing by doing it.
        API and database errors are reported in the result, never raised;
        each is also logged once with its traceback.

        A 429 sets ``rate_limited`` and ``truncated`` but not
        ``partial_failure``; any other recorded error sets ``partial_failure``.
        A failure on the first page returns zero counts and the error.

        ``lock`` is the sync lock's handle. If its heartbeat finds the lock lost,
        the run stops at the next check point (before a page fetch, or before a
        fetched page is normalized and written) with a ``LockLost`` error,
        ``partial_failure``, ``truncated`` and ``lock_lost``. Expiry still runs.
        """
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1.")
        if start_page < 1:
            raise ValueError("start_page must be >= 1.")

        sync_now = _ensure_utc(now) if now is not None else datetime.now(UTC)
        source_name = "arbeitnow"
        seen: set[tuple[str, str]] = set()
        errors: list[SyncError] = []
        pages_fetched = raw_items = duplicates = 0
        inserted = refreshed = content_changed = reposts_merged = 0
        feed_end = cap_reached = rate_limited = partial_failure = lock_lost = False

        def stop_if_lock_lost(at_page: int) -> bool:
            nonlocal lock_lost, partial_failure
            if lock is None or not lock.lost:
                return False
            lock_lost = partial_failure = True
            errors.append(
                SyncError(
                    page=at_page,
                    type="LockLost",
                    message=f"The sync lock was lost ({lock.lost_reason}); the run stopped.",
                )
            )
            return True

        page = start_page

        while True:
            if pages_fetched >= max_pages:
                cap_reached = True
                logger.info(
                    "Job sync stopped at the page cap with more pages available",
                    extra={"event": "job_sync_cap_reached", "max_pages": max_pages},
                )
                break
            if pages_fetched > 0 and self._page_delay > 0:
                await self._sleep(self._page_delay)
            if stop_if_lock_lost(page):  # check point 1: before each page fetch
                break

            try:
                page_result = await self._job_client.fetch_page(page=page)
            except APIRateLimitError as exc:
                rate_limited = True
                errors.append(_sync_error(page, exc))
                break
            except Exception as exc:
                partial_failure = True
                errors.append(_record_failure("fetch", page, exc))
                break

            pages_fetched += 1
            source_name = page_result.source or source_name

            if not page_result.items:
                # Normally the feed end. With links.next still set, the feed
                # may be incomplete: stop, but do not report it as complete.
                feed_end = not page_result.has_next
                if page_result.has_next:
                    logger.warning(
                        "Job sync got an empty page that still links to a next page; stopping",
                        extra={"event": "job_sync_empty_page_with_next", "page": page},
                    )
                    partial_failure = True
                    errors.append(
                        SyncError(
                            page=page,
                            type="EmptyPageWithNext",
                            message="The page had no items but links.next was set.",
                        )
                    )
                break

            if stop_if_lock_lost(page):  # check point 2: before the page is written
                break
            try:
                page_unique = self._dedupe_page(page_result.items, seen)
            except Exception as exc:
                # The page's items are not counted, so raw == unique + duplicates holds.
                partial_failure = True
                errors.append(_record_failure("normalize", page, exc))
                break
            raw_items += len(page_result.items)
            duplicates += len(page_result.items) - len(page_unique)
            seen.update(page_unique)

            try:
                async with self._transaction():
                    counts = await self._repo.upsert_batch(
                        list(page_unique.values()),
                        now=sync_now,
                        ttl_days=self._ttl_days,
                    )
            except Exception as exc:
                partial_failure = True
                errors.append(_record_failure("write", page, exc))
                break

            inserted += counts.inserted
            refreshed += counts.refreshed
            content_changed += counts.content_changed
            reposts_merged += counts.reposts_merged

            if not page_result.has_next:
                feed_end = True
                break
            if page_result.next_page is None:
                partial_failure = True
                errors.append(
                    SyncError(
                        page=page,
                        type="InvalidPagination",
                        message="links.next is set but has no page number.",
                    )
                )
                break
            page = page_result.next_page

        expired = 0
        try:
            async with self._transaction():
                expired = await self._repo.mark_expired_postings(now=sync_now)
        except Exception as exc:
            partial_failure = True
            errors.append(_record_failure("expiry", None, exc))

        outcome: SyncOutcome
        if partial_failure:
            outcome = "partial_failure"
        elif rate_limited:
            outcome = "rate_limited"
        elif cap_reached:
            outcome = "cap_reached"
        else:
            outcome = "feed_end_reached"

        return JobSyncResult(
            source=source_name,
            outcome=outcome,
            pages_fetched=pages_fetched,
            raw_items_fetched=raw_items,
            unique_jobs=len(seen),
            duplicates_skipped=duplicates,
            inserted=inserted,
            refreshed=refreshed,
            content_changed=content_changed,
            reposts_merged=reposts_merged,
            expired=expired,
            cap_reached=cap_reached,
            rate_limited=rate_limited,
            truncated=not feed_end or start_page > 1,
            partial_failure=partial_failure,
            lock_lost=lock_lost,
            errors=tuple(errors),
        )

    def _dedupe_page(
        self,
        items: list[RawJobPosting],
        seen: set[tuple[str, str]],
    ) -> dict[tuple[str, str], NormalizedJobRecord]:
        """Normalize a page and drop keys already seen on earlier pages.

        Earlier pages win (their row is already committed); within the page the
        last occurrence wins.
        """
        unique: dict[tuple[str, str], NormalizedJobRecord] = {}
        for item in items:
            record = normalize_raw_job(item, self._taxonomy)
            key = (record.source, record.external_id)
            if key in seen:
                continue
            unique[key] = record
        return unique

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self._session.in_transaction():
            async with self._session.begin_nested():
                yield
        else:
            async with self._session.begin():
                yield


def _record_failure(step: str, page: int | None, exc: Exception) -> SyncError:
    """Log a failure once with its traceback, then summarize it for the result.

    The database engine hides statement parameters (``hide_parameters``), so
    neither the traceback nor the message carries job text.
    """
    logger.warning(
        "Job sync %s failed on page %s: %s",
        step,
        page,
        type(exc).__name__,
        exc_info=exc,
        extra={"event": "job_sync_failure", "step": step, "page": page},
    )
    return _sync_error(page, exc)


def _sync_error(page: int | None, exc: Exception) -> SyncError:
    message = str(exc).strip() or type(exc).__name__
    if len(message) > _ERROR_MESSAGE_MAX_CHARS:
        message = message[: _ERROR_MESSAGE_MAX_CHARS - 3] + "..."
    return SyncError(page=page, type=type(exc).__name__, message=message)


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
