"""Job sync contract: pagination, run-level de-duplication, failures, expiry, versions.

Uses a fake job client returning synthetic pages, a no-op sleeper and a SQLite
database built by the real Alembic migrations. Page caps and delays here are
arbitrary test values: the provisional JOB_SYNC_* settings are never asserted.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.job_api_client import JobSearchPage, RawJobPosting
from app.core.exceptions import (
    APIRateLimitError,
    APITimeoutError,
    ExternalAPIError,
    InvalidResponseError,
)
from app.models.job import JobPosting
from app.services import job_ingestor
from app.services.job_ingestor import NORMALIZATION_VERSION, JobIngestor, JobSyncResult
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def job(external_id: str, *, title: str = "Python Developer", remote: bool | None = None):
    return RawJobPosting(
        title=title,
        company="Acme",
        description=f"<p>{title} at Acme, ref {external_id}. Python and FastAPI.</p>",
        url=f"https://www.arbeitnow.com/jobs/{external_id}",
        source="arbeitnow",
        published_at=None,
        salary_min=None,
        salary_max=None,
        external_id=external_id,
        remote=remote,
    )


class FakeFeed:
    """Synthetic provider: page N links to N+1 except the last (links.next = null)."""

    def __init__(
        self,
        pages: list[list[RawJobPosting]],
        *,
        failures: dict[int, Exception] | None = None,
        next_on_last: bool = False,
    ) -> None:
        self._pages = pages
        self._failures = failures or {}
        self._next_on_last = next_on_last
        self.calls: list[int] = []

    async def fetch_page(self, page: int = 1, **_filters: object) -> JobSearchPage:
        self.calls.append(page)
        if page in self._failures:
            raise self._failures[page]
        items = self._pages[page - 1] if page <= len(self._pages) else []
        is_last = page >= len(self._pages)
        has_next = not is_last or self._next_on_last
        return JobSearchPage(
            items=list(items),
            page=page,
            next_page=page + 1 if has_next else None,
            next_url=f"https://example.test/api?page={page + 1}" if has_next else None,
            per_page=len(items),
            source="arbeitnow",
        )


class RecordingSleeper:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def feed_of(page_count: int, per_page: int = 2) -> list[list[RawJobPosting]]:
    return [[job(f"p{p}-j{i}") for i in range(per_page)] for p in range(1, page_count + 1)]


async def run(
    session: AsyncSession,
    taxonomy: SkillTaxonomy,
    feed: FakeFeed,
    *,
    max_pages: int,
    start_page: int = 1,
    delay: float = 0.0,
    sleeper: RecordingSleeper | None = None,
    now: datetime = NOW,
) -> JobSyncResult:
    ingestor = JobIngestor(
        job_client=feed,
        session=session,
        taxonomy=taxonomy,
        page_delay_seconds=delay,
        sleep=sleeper or RecordingSleeper(),
    )
    return await ingestor.sync_jobs(max_pages=max_pages, start_page=start_page, now=now)


async def rows(session: AsyncSession) -> dict[str, JobPosting]:
    result = await session.execute(select(JobPosting))
    return {row.external_id: row for row in result.scalars()}


async def seed_expiring_row(session: AsyncSession) -> None:
    """An active row whose expires_at is already past at NOW."""
    session.add(
        JobPosting(
            external_id="stale-1",
            source="arbeitnow",
            content_hash="0" * 64,
            title="Old",
            company="Old Co",
            url="https://www.arbeitnow.com/jobs/stale-1",
            first_seen_at=NOW - timedelta(days=40),
            last_seen_at=NOW - timedelta(days=31),
            expires_at=NOW - timedelta(days=1),
            is_expired=False,
        )
    )
    await session.commit()


def assert_count_invariant(result: JobSyncResult) -> None:
    assert result.raw_items_fetched == result.unique_jobs + result.duplicates_skipped


# --- end of feed --------------------------------------------------------------


async def test_links_next_null_ends_the_run(db_session, taxonomy) -> None:
    feed = FakeFeed(feed_of(3))
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2, 3]
    assert result.outcome == "feed_end_reached"
    assert (result.cap_reached, result.truncated, result.partial_failure) == (False, False, False)
    assert (result.pages_fetched, result.raw_items_fetched, result.unique_jobs) == (3, 6, 6)
    assert result.inserted == 6
    assert result.errors == ()
    assert_count_invariant(result)


async def test_empty_page_stops_even_if_next_is_set(db_session, taxonomy, caplog) -> None:
    feed = FakeFeed([[job("a")], []], next_on_last=True)
    with caplog.at_level(logging.WARNING, logger="app.services.job_ingestor"):
        result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2]
    # Stopped, but the feed may be incomplete: not reported as a clean feed end.
    assert result.outcome == "partial_failure"
    assert (result.truncated, result.partial_failure, result.cap_reached) == (True, True, False)
    assert [(e.page, e.type) for e in result.errors] == [(2, "EmptyPageWithNext")]
    assert result.pages_fetched == 2
    assert result.unique_jobs == 1
    assert any("empty page" in r.getMessage() for r in caplog.records)


async def test_empty_page_with_null_next_is_a_clean_feed_end(db_session, taxonomy) -> None:
    feed = FakeFeed([[job("a")], []])  # page 2: no items, links.next null
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2]
    assert result.outcome == "feed_end_reached"
    assert (result.truncated, result.partial_failure) == (False, False)
    assert result.errors == ()


async def test_start_page_after_one_is_reported_as_truncated(db_session, taxonomy) -> None:
    feed = FakeFeed(feed_of(3))
    result = await run(db_session, taxonomy, feed, max_pages=10, start_page=2)
    assert feed.calls == [2, 3]
    assert result.truncated is True


# --- page cap -----------------------------------------------------------------


@pytest.mark.parametrize("max_pages", [3, 5])
async def test_cap_reached_when_more_pages_exist(db_session, taxonomy, max_pages, caplog) -> None:
    feed = FakeFeed(feed_of(max_pages + 2))
    with caplog.at_level(logging.INFO, logger="app.services.job_ingestor"):
        result = await run(db_session, taxonomy, feed, max_pages=max_pages)

    # Reaching the cap is expected (every manual sync does), so it is not a warning.
    cap_logs = [r for r in caplog.records if getattr(r, "event", None) == "job_sync_cap_reached"]
    assert [r.levelno for r in cap_logs] == [logging.INFO]

    assert feed.calls == list(range(1, max_pages + 1))
    assert result.outcome == "cap_reached"
    assert result.cap_reached is True
    assert result.truncated is True
    assert result.partial_failure is False
    assert result.pages_fetched == max_pages


@pytest.mark.parametrize("max_pages", [3, 5])
async def test_cap_not_reached_when_feed_ends_on_the_last_allowed_page(
    db_session, taxonomy, max_pages
) -> None:
    feed = FakeFeed(feed_of(max_pages))
    result = await run(db_session, taxonomy, feed, max_pages=max_pages)
    assert result.outcome == "feed_end_reached"
    assert result.cap_reached is False
    assert result.truncated is False


# --- pacing -------------------------------------------------------------------


async def test_delay_is_applied_between_requests_only(db_session, taxonomy) -> None:
    sleeper = RecordingSleeper()
    await run(db_session, taxonomy, FakeFeed(feed_of(4)), max_pages=10, delay=7.5, sleeper=sleeper)
    assert sleeper.delays == [7.5, 7.5, 7.5]  # none before the first or after the last page


async def test_zero_delay_never_sleeps(db_session, taxonomy) -> None:
    sleeper = RecordingSleeper()
    await run(db_session, taxonomy, FakeFeed(feed_of(3)), max_pages=10, delay=0, sleeper=sleeper)
    assert sleeper.delays == []


# --- observed feed sizes (literal test values, not the settings) ------------


async def test_35_page_cap_with_next_on_page_35_sleeps_34_times(db_session, taxonomy) -> None:
    sleeper = RecordingSleeper()
    feed = FakeFeed(feed_of(40, per_page=1))
    result = await run(db_session, taxonomy, feed, max_pages=35, delay=15.0, sleeper=sleeper)

    assert feed.calls == list(range(1, 36))  # page 36 is never requested
    assert result.pages_fetched == 35
    assert (result.cap_reached, result.truncated, result.partial_failure) == (True, True, False)
    assert sleeper.delays == [15.0] * 34


async def test_28_page_feed_under_a_35_page_cap_ends_naturally(db_session, taxonomy) -> None:
    sleeper = RecordingSleeper()
    feed = FakeFeed(feed_of(28, per_page=1))
    result = await run(db_session, taxonomy, feed, max_pages=35, delay=15.0, sleeper=sleeper)

    assert feed.calls == list(range(1, 29))
    assert result.outcome == "feed_end_reached"
    assert (result.cap_reached, result.truncated) == (False, False)
    assert len(sleeper.delays) == 27


# --- run-level de-duplication -------------------------------------------------


async def test_normalization_failure_keeps_the_count_invariant(
    db_session, taxonomy, monkeypatch, caplog
) -> None:
    real = job_ingestor.normalize_raw_job

    def failing_on_one_item(item, tax):
        if item.external_id == "p2-j1":
            raise ValueError("bad item")
        return real(item, tax)

    monkeypatch.setattr(job_ingestor, "normalize_raw_job", failing_on_one_item)
    with caplog.at_level(logging.WARNING, logger="app.services.job_ingestor"):
        result = await run(db_session, taxonomy, FakeFeed(feed_of(3)), max_pages=10)

    assert result.outcome == "partial_failure"
    assert result.pages_fetched == 2
    # Page 2 failed to normalize, so none of its items are counted.
    assert (result.raw_items_fetched, result.unique_jobs, result.duplicates_skipped) == (2, 2, 0)
    assert_count_invariant(result)
    assert result.inserted == 2
    assert [(e.page, e.type) for e in result.errors] == [(2, "ValueError")]
    steps = [r.step for r in caplog.records if getattr(r, "event", None) == "job_sync_failure"]
    assert steps == ["normalize"]


async def test_cross_page_duplicates_are_skipped_and_first_occurrence_wins(
    db_session, taxonomy
) -> None:
    feed = FakeFeed(
        [
            [job("a"), job("b", title="Backend Engineer")],
            [job("b", title="Renamed On Page Two"), job("c")],
            [job("c"), job("d")],
        ]
    )
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert (result.raw_items_fetched, result.unique_jobs, result.duplicates_skipped) == (6, 4, 2)
    assert (result.inserted, result.refreshed) == (4, 0)  # repeats are not written again
    assert_count_invariant(result)
    stored = await rows(db_session)
    assert set(stored) == {"a", "b", "c", "d"}
    assert stored["b"].title == "Backend Engineer"


async def test_within_page_duplicates_keep_the_last_occurrence(db_session, taxonomy) -> None:
    feed = FakeFeed([[job("a", title="First Title"), job("a", title="Last Title")]])
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert (result.raw_items_fetched, result.unique_jobs, result.duplicates_skipped) == (2, 1, 1)
    assert (await rows(db_session))["a"].title == "Last Title"


async def test_refreshed_and_content_changed_across_runs(db_session, taxonomy) -> None:
    await run(db_session, taxonomy, FakeFeed([[job("a"), job("b")]]), max_pages=10)
    second = await run(
        db_session,
        taxonomy,
        FakeFeed([[job("a"), job("b", title="Senior Python Developer"), job("c")]]),
        max_pages=10,
        now=NOW + timedelta(hours=6),
    )
    assert (second.inserted, second.refreshed, second.content_changed) == (1, 2, 1)


# --- failures -------------------------------------------------------------------


async def test_rate_limit_stops_at_once_keeps_pages_and_runs_expiry(db_session, taxonomy) -> None:
    await seed_expiring_row(db_session)
    feed = FakeFeed(
        feed_of(4),
        failures={2: APIRateLimitError("Too many requests", provider="Arbeitnow")},
    )
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2]  # no retry, no further page
    assert result.outcome == "rate_limited"
    # A 429 alone is not a partial failure.
    assert (result.rate_limited, result.truncated, result.partial_failure) == (True, True, False)
    assert result.pages_fetched == 1
    assert [(e.page, e.type) for e in result.errors] == [(2, "APIRateLimitError")]
    assert result.expired == 1
    stored = await rows(db_session)
    assert {"p1-j0", "p1-j1"} <= set(stored)
    assert stored["stale-1"].is_expired is True


async def test_api_error_on_first_page_returns_a_partial_result(db_session, taxonomy) -> None:
    await seed_expiring_row(db_session)
    feed = FakeFeed(
        feed_of(2),
        failures={1: ExternalAPIError("Bad gateway", provider="Arbeitnow", status_code=502)},
    )
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert result.outcome == "partial_failure"
    assert result.rate_limited is False
    assert (result.partial_failure, result.truncated) == (True, True)
    counts = (
        result.pages_fetched,
        result.raw_items_fetched,
        result.unique_jobs,
        result.duplicates_skipped,
        result.inserted,
        result.refreshed,
        result.content_changed,
        result.reposts_merged,
    )
    assert counts == (0,) * 8
    assert [(e.page, e.type, e.message) for e in result.errors] == [
        (1, "ExternalAPIError", "Bad gateway")
    ]
    assert result.expired == 1


@pytest.mark.parametrize(
    "error",
    [
        ExternalAPIError("Service unavailable", provider="Arbeitnow", status_code=503),
        APITimeoutError("Arbeitnow API request timed out after 15.0s.", provider="Arbeitnow"),
        InvalidResponseError("Expected a JSON object", provider="Arbeitnow", status_code=200),
    ],
    ids=["5xx", "timeout", "invalid-json"],
)
async def test_api_error_on_page_2_is_a_partial_failure_and_runs_expiry(
    db_session, taxonomy, error
) -> None:
    await seed_expiring_row(db_session)
    feed = FakeFeed(feed_of(4), failures={2: error})
    result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2]  # stops fetching
    assert result.outcome == "partial_failure"
    assert (result.partial_failure, result.truncated, result.rate_limited) == (True, True, False)
    assert result.pages_fetched == 1
    assert result.inserted == 2  # page 1 is kept
    assert [(e.page, e.type) for e in result.errors] == [(2, type(error).__name__)]
    assert result.expired == 1


async def test_non_api_exception_from_the_client_still_runs_expiry(
    db_session, taxonomy, caplog
) -> None:
    await seed_expiring_row(db_session)
    feed = FakeFeed(feed_of(3), failures={2: ValueError("unexpected payload shape")})
    with caplog.at_level(logging.WARNING, logger="app.services.job_ingestor"):
        result = await run(db_session, taxonomy, feed, max_pages=10)

    assert feed.calls == [1, 2]
    assert result.outcome == "partial_failure"
    assert result.partial_failure is True
    assert [(e.page, e.type, e.message) for e in result.errors] == [
        (2, "ValueError", "unexpected payload shape")
    ]
    assert result.expired == 1
    # The original exception, with its traceback, is logged for debugging.
    failures = [r for r in caplog.records if getattr(r, "event", None) == "job_sync_failure"]
    assert len(failures) == 1
    assert isinstance(failures[0].exc_info[1], ValueError)


async def test_database_error_on_a_page_keeps_earlier_pages_and_runs_expiry(
    db_session, taxonomy, monkeypatch
) -> None:
    await seed_expiring_row(db_session)
    ingestor = JobIngestor(
        job_client=FakeFeed(feed_of(3)),
        session=db_session,
        taxonomy=taxonomy,
        sleep=RecordingSleeper(),
    )
    original = ingestor._repo.upsert_batch
    calls = 0

    async def failing_on_second_page(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("database went away")
        return await original(*args, **kwargs)

    monkeypatch.setattr(ingestor._repo, "upsert_batch", failing_on_second_page)
    result = await ingestor.sync_jobs(max_pages=10, now=NOW)

    assert result.outcome == "partial_failure"
    assert result.pages_fetched == 2
    assert result.inserted == 2
    assert [(e.page, e.type) for e in result.errors] == [(2, "RuntimeError")]
    assert result.expired == 1
    stored = await rows(db_session)
    assert {"p1-j0", "p1-j1"} <= set(stored)
    assert "p2-j0" not in stored  # the failed page's transaction rolled back


async def test_failing_expiry_is_recorded_not_raised(db_session, taxonomy, monkeypatch) -> None:
    ingestor = JobIngestor(job_client=FakeFeed(feed_of(1)), session=db_session, taxonomy=taxonomy)

    async def broken_expiry(**_kwargs):
        raise RuntimeError("expiry failed")

    monkeypatch.setattr(ingestor._repo, "mark_expired_postings", broken_expiry)
    result = await ingestor.sync_jobs(max_pages=10, now=NOW)

    assert result.outcome == "partial_failure"
    assert result.inserted == 2  # pages were kept
    assert [(e.page, e.type) for e in result.errors] == [(None, "RuntimeError")]


async def test_expiry_failure_after_a_page_error_keeps_the_original_error(
    db_session, taxonomy, monkeypatch
) -> None:
    feed = FakeFeed(feed_of(3), failures={2: ExternalAPIError("Bad gateway", provider="X")})
    ingestor = JobIngestor(job_client=feed, session=db_session, taxonomy=taxonomy)

    async def broken_expiry(**_kwargs):
        raise RuntimeError("expiry failed")

    monkeypatch.setattr(ingestor._repo, "mark_expired_postings", broken_expiry)
    result = await ingestor.sync_jobs(max_pages=10, now=NOW)

    assert result.outcome == "partial_failure"
    assert [(e.page, e.type, e.message) for e in result.errors] == [
        (2, "ExternalAPIError", "Bad gateway"),  # the original sync error comes first
        (None, "RuntimeError", "expiry failed"),
    ]
    assert result.expired == 0


async def test_expiry_failure_turns_a_rate_limited_run_into_a_partial_failure(
    db_session, taxonomy, monkeypatch
) -> None:
    feed = FakeFeed(feed_of(3), failures={2: APIRateLimitError("429", provider="X")})
    ingestor = JobIngestor(job_client=feed, session=db_session, taxonomy=taxonomy)

    async def broken_expiry(**_kwargs):
        raise RuntimeError("expiry failed")

    monkeypatch.setattr(ingestor._repo, "mark_expired_postings", broken_expiry)
    result = await ingestor.sync_jobs(max_pages=10, now=NOW)

    assert (result.rate_limited, result.partial_failure) == (True, True)
    assert result.outcome == "partial_failure"  # never reported as a clean run


async def test_truncated_run_expires_only_jobs_past_the_30_day_threshold(
    db_session, taxonomy
) -> None:
    """A job missing from a cut-short run is not expired while it was seen recently."""
    await seed_expiring_row(db_session)  # last seen 31 days ago
    first = await run(db_session, taxonomy, FakeFeed(feed_of(2)), max_pages=10)
    assert first.inserted == 4

    later = NOW + timedelta(days=29)
    feed = FakeFeed(feed_of(2), failures={2: APIRateLimitError("429", provider="X")})
    result = await run(db_session, taxonomy, feed, max_pages=10, now=later)

    assert result.truncated is True
    assert result.expired == 0  # stale-1 was already expired by the first run
    stored = await rows(db_session)
    assert stored["stale-1"].is_expired is True
    # p2 jobs were not seen in the truncated run but were seen 29 days ago.
    assert stored["p2-j0"].is_expired is False
    assert stored["p2-j1"].is_expired is False


async def test_long_error_messages_are_truncated(db_session, taxonomy) -> None:
    feed = FakeFeed(feed_of(1), failures={1: RuntimeError("x" * 5000)})
    result = await run(db_session, taxonomy, feed, max_pages=10)
    assert len(result.errors[0].message) <= 500


# --- version stamping -----------------------------------------------------------


async def test_rows_are_stamped_with_normalization_metadata(db_session, taxonomy) -> None:
    feed = FakeFeed([[job("r1", remote=True), job("r2", remote=None)]])
    await run(db_session, taxonomy, feed, max_pages=10)

    stored = await rows(db_session)
    for row in stored.values():
        assert row.normalization_version == NORMALIZATION_VERSION
        assert row.taxonomy_version == taxonomy.version
        assert row.normalized_at is not None
        assert row.normalized_at.replace(tzinfo=UTC) == NOW
    assert stored["r1"].provider_remote is True
    assert stored["r2"].provider_remote is None


async def test_rows_written_before_versioning_default_to_stale(db_session) -> None:
    await seed_expiring_row(db_session)
    row = (await rows(db_session))["stale-1"]
    assert row.normalization_version == 0
    assert row.taxonomy_version is None
    assert row.normalized_at is None


# --- lost sync lock (P1) ------------------------------------------------------------------------


class LosingFeed(FakeFeed):
    """Marks the lock handle lost when ``lose_at_page`` is requested."""

    def __init__(self, pages, handle, *, lose_at_page: int) -> None:
        super().__init__(pages)
        self._handle = handle
        self._lose_at_page = lose_at_page

    async def fetch_page(self, page: int = 1, **filters: object) -> JobSearchPage:
        if page == self._lose_at_page:
            self._handle.mark_lost("heartbeat_failed")
        return await super().fetch_page(page, **filters)


def _ingestor(session, taxonomy, feed) -> JobIngestor:
    return JobIngestor(
        job_client=feed, session=session, taxonomy=taxonomy, sleep=RecordingSleeper()
    )


async def test_lock_lost_after_a_write_stops_before_the_next_fetch(db_session, taxonomy) -> None:
    from app.services.sync_lock import LockHandle

    await seed_expiring_row(db_session)
    handle = LockHandle()
    feed = FakeFeed(feed_of(4))
    ingestor = _ingestor(db_session, taxonomy, feed)
    original = ingestor._repo.upsert_batch

    async def write_then_lose(*args, **kwargs):
        counts = await original(*args, **kwargs)
        handle.mark_lost("heartbeat_timeout")  # lost while page 1 was being written
        return counts

    ingestor._repo.upsert_batch = write_then_lose  # type: ignore[method-assign]
    result = await ingestor.sync_jobs(max_pages=10, now=NOW, lock=handle)

    assert feed.calls == [1]  # page 2 was never fetched
    assert result.outcome == "partial_failure"
    assert (result.lock_lost, result.partial_failure, result.truncated) == (True, True, True)
    assert [(e.page, e.type) for e in result.errors] == [(2, "LockLost")]
    assert "heartbeat_timeout" in result.errors[0].message
    assert result.inserted == 2  # page 1 kept
    assert result.expired == 1  # expiry still ran
    assert_count_invariant(result)


async def test_lock_lost_during_a_fetch_means_the_page_is_not_written(db_session, taxonomy) -> None:
    from app.services.sync_lock import LockHandle

    handle = LockHandle()
    feed = LosingFeed(feed_of(4), handle, lose_at_page=2)
    result = await _ingestor(db_session, taxonomy, feed).sync_jobs(
        max_pages=10, now=NOW, lock=handle
    )

    assert feed.calls == [1, 2]
    assert result.pages_fetched == 2
    assert result.inserted == 2  # only page 1
    assert result.raw_items_fetched == 2  # page 2 was not counted or written
    assert [(e.page, e.type) for e in result.errors] == [(2, "LockLost")]
    assert result.lock_lost is True
    stored = await rows(db_session)
    assert not {"p2-j0", "p2-j1"} & set(stored)
    assert_count_invariant(result)


async def test_a_healthy_lock_changes_nothing(db_session, taxonomy) -> None:
    from app.services.sync_lock import LockHandle

    feed = FakeFeed(feed_of(3))
    result = await _ingestor(db_session, taxonomy, feed).sync_jobs(
        max_pages=10, now=NOW, lock=LockHandle()
    )
    assert result.outcome == "feed_end_reached"
    assert result.lock_lost is False and result.errors == ()
