"""embed-jobs workflow (plan section 8): selection, atomic batches, retry, resume, lock loss.

SQLite built by the real migrations, the fake embedder (no model files), no
network. Batch sizes and caps here are arbitrary test values.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.embedding import JobEmbedding, vector_from_bytes
from app.models.job import JobPosting
from app.repositories.embedding_repository import EmbeddingRepository
from app.services import job_embedder as job_embedder_module
from app.services.embedding_text import aggregate_windows, job_input_text, window_text
from app.services.embeddings.errors import WindowingError
from app.services.embeddings.service import EmbeddingService
from app.services.embeddings.version import build_embedding_version, input_hash
from app.services.job_embedder import JobEmbedder, embedding_version_for
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.sync_lock import LockHandle, advisory_lock
from tests.fakes.embedder import FakeEmbedder
from tests.unit.test_sync_lock import FakeConnection, _connector

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
TAXONOMY_VERSION = "abcdef0123456789"
SENTINEL = "SENTINEL-JOB-TEXT-7f3a"


def _job(
    title: str,
    *,
    required=("python",),
    preferred=(),
    expired: bool = False,
    normalization_version: int = NORMALIZATION_VERSION,
    taxonomy_version: str | None = TAXONOMY_VERSION,
    published_days_ago: int = 1,
    description: str | None = None,
) -> JobPosting:
    return JobPosting(
        id=uuid.uuid4(),
        external_id=f"{title}-{uuid.uuid4().hex[:6]}",
        content_hash=uuid.uuid4().hex * 2,
        source="arbeitnow",
        title=title,
        company="Acme",
        url=f"https://example.test/{title}",
        description_clean=description or f"{title} builds services. {SENTINEL} Python team.",
        required_skills=list(required),
        preferred_skills=list(preferred),
        first_seen_at=NOW - timedelta(days=2),
        last_seen_at=NOW,
        expires_at=NOW + timedelta(days=30),
        is_expired=expired,
        published_at=NOW - timedelta(days=published_days_ago),
        normalization_version=normalization_version,
        taxonomy_version=taxonomy_version,
    )


async def _seed(session: AsyncSession, *jobs: JobPosting) -> list[JobPosting]:
    session.add_all(jobs)
    await session.commit()
    return list(jobs)


def _embedder_run(
    session: AsyncSession,
    fake: FakeEmbedder | None = None,
    *,
    batch: int = 64,
    max_jobs: int = 2000,
) -> JobEmbedder:
    fake = fake or FakeEmbedder()
    service = EmbeddingService(lambda: fake, inference_timeout_seconds=0)
    return JobEmbedder(
        session=session,
        embedder=fake,
        service=service,
        taxonomy_version=TAXONOMY_VERSION,
        job_batch_size=batch,
        max_jobs=max_jobs,
    )


async def _rows(session: AsyncSession) -> dict[uuid.UUID, JobEmbedding]:
    result = await session.execute(select(JobEmbedding).execution_options(populate_existing=True))
    return {row.job_id: row for row in result.scalars()}


def _assert_invariant(result) -> None:
    assert result.selected >= result.embedded + result.failed - 0  # failed may include none
    assert result.failed == len([e for e in result.errors if e.job_id is not None])


# --- selection and writes ------------------------------------------------------------------


async def test_embeds_only_eligible_jobs(db_session) -> None:
    good, other = await _seed(
        db_session, _job("Backend"), _job("Data", required=(), preferred=("sql",))
    )
    await _seed(
        db_session,
        _job("Expired", expired=True),
        _job("NoSkills", required=()),
        _job("Unversioned", normalization_version=0),
        _job("OldTaxonomy", taxonomy_version="0000000000000000"),
    )
    result = await _embedder_run(db_session).run(now=NOW)

    assert result.outcome == "completed"
    assert (result.selected, result.embedded, result.failed) == (2, 2, 0)
    rows = await _rows(db_session)
    assert set(rows) == {good.id, other.id}
    fake = FakeEmbedder()
    version = embedding_version_for(fake)
    assert version == build_embedding_version(revision="0" * 40, backend="fake")
    for job in (good, other):
        row = rows[job.id]
        text = job_input_text(
            title=job.title,
            required_skills=job.required_skills,
            preferred_skills=job.preferred_skills,
            description=job.description_clean,
        )
        assert row.embedding_version == version
        assert row.input_hash == input_hash(text, version=version)
        windowed = window_text(text, fake)
        assert row.window_count == len(windowed.windows) >= 1
        assert row.token_count == windowed.token_count
        assert len(row.vector) == row.dim * 4
        expected = aggregate_windows(fake.embed(list(windowed.windows)))
        np.testing.assert_allclose(vector_from_bytes(row.vector, row.dim), expected, rtol=1e-6)
        assert row.created_at == row.updated_at == NOW


async def test_unchanged_jobs_are_never_re_embedded(db_session) -> None:
    await _seed(db_session, _job("A"), _job("B"))
    await _embedder_run(db_session).run(now=NOW)
    fake = FakeEmbedder()
    second = await _embedder_run(db_session, fake).run(now=NOW + timedelta(hours=1))

    assert (second.selected, second.embedded, second.up_to_date) == (0, 0, 2)
    assert fake.embed_calls == []
    assert all(row.updated_at == NOW for row in (await _rows(db_session)).values())


async def test_a_changed_job_is_re_embedded_in_place(db_session) -> None:
    [job] = await _seed(db_session, _job("Backend"))
    await _embedder_run(db_session).run(now=NOW)
    before = (await _rows(db_session))[job.id]
    old_id, old_hash = before.id, before.input_hash

    job.description_clean = "Rewritten description with Go and Kubernetes."
    await db_session.commit()
    later = NOW + timedelta(days=1)
    result = await _embedder_run(db_session).run(now=later)

    assert (result.selected, result.embedded) == (1, 1)
    after = (await _rows(db_session))[job.id]
    assert after.id == old_id  # updated, not duplicated
    assert after.input_hash != old_hash
    assert (after.created_at, after.updated_at) == (NOW, later)
    assert await db_session.scalar(select(func.count()).select_from(JobEmbedding)) == 1


async def test_rows_of_another_version_are_ignored(db_session) -> None:
    [job] = await _seed(db_session, _job("Backend"))
    async with db_session.begin():
        db_session.add(
            JobEmbedding(
                job_id=job.id,
                embedding_version="some-older-version",
                input_hash="0" * 64,
                dim=2,
                window_count=1,
                token_count=1,
                vector=b"\x00" * 8,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    result = await _embedder_run(db_session).run(now=NOW)
    assert result.embedded == 1  # the old-version row did not count as up to date
    versions = {
        r.embedding_version for r in (await db_session.execute(select(JobEmbedding))).scalars()
    }
    assert versions == {"some-older-version", embedding_version_for(FakeEmbedder())}


async def test_newest_jobs_first_and_the_cap_resumes_next_run(db_session) -> None:
    jobs = await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(5)])
    first = await _embedder_run(db_session, max_jobs=2).run(now=NOW)

    assert (first.selected, first.embedded, first.more_pending) == (2, 2, True)
    assert set(await _rows(db_session)) == {jobs[0].id, jobs[1].id}  # newest two

    second = await _embedder_run(db_session, max_jobs=2).run(now=NOW)
    third = await _embedder_run(db_session, max_jobs=2).run(now=NOW)
    assert (second.embedded, second.more_pending) == (2, True)
    assert (third.embedded, third.more_pending, third.up_to_date) == (1, False, 4)
    assert len(await _rows(db_session)) == 5


async def test_jobs_are_embedded_in_batches(db_session) -> None:
    await _seed(db_session, *[_job(f"J{i}") for i in range(5)])
    fake = FakeEmbedder()
    result = await _embedder_run(db_session, fake, batch=2).run(now=NOW)

    assert result.embedded == 5
    assert len(fake.embed_calls) == 3  # batches of 2, 2, 1 jobs; one embedding call each


# --- failures ------------------------------------------------------------------------------


class PoisonEmbedder(FakeEmbedder):
    """Fails any embedding call that contains a window with ``poison``."""

    def __init__(self, poison: str) -> None:
        super().__init__()
        self.poison = poison

    def embed(self, texts, *, control=None):
        if any(self.poison in text for text in texts):
            raise RuntimeError(f"cannot embed {texts!r}")  # message quotes input on purpose
        return super().embed(texts, control=control)


async def test_a_failing_batch_is_retried_job_by_job(db_session, caplog) -> None:
    good1, bad, good2 = await _seed(
        db_session,
        _job("Good1", published_days_ago=1),
        _job("Bad", published_days_ago=2, description=f"POISON {SENTINEL}"),
        _job("Good2", published_days_ago=3),
    )
    with caplog.at_level(logging.INFO):
        result = await _embedder_run(db_session, PoisonEmbedder("POISON"), batch=10).run(now=NOW)

    assert result.outcome == "partial_failure"
    assert (result.embedded, result.failed) == (2, 1)
    assert result.failed_job_ids == (str(bad.id),)
    assert [(e.step, e.type, e.job_id) for e in result.errors] == [
        ("inference", "EmbeddingInferenceError", str(bad.id))
    ]
    assert set(await _rows(db_session)) == {good1.id, good2.id}

    # The failed job stays eligible and is the only one selected next time.
    retry = await _embedder_run(db_session).run(now=NOW)
    assert (retry.selected, retry.embedded, retry.up_to_date) == (1, 1, 2)

    text = caplog.text
    assert SENTINEL not in text and "POISON" not in text  # no job text, no messages
    assert str(bad.id) in text


async def test_a_job_that_cannot_be_windowed_fails_alone(db_session, monkeypatch) -> None:
    ok, broken = await _seed(db_session, _job("Ok"), _job("Broken", published_days_ago=5))
    real = job_embedder_module.window_text

    def fake_window_text(text, counter):
        if text.startswith("Broken"):
            raise WindowingError("cannot cut")
        return real(text, counter)

    monkeypatch.setattr(job_embedder_module, "window_text", fake_window_text)
    result = await _embedder_run(db_session).run(now=NOW)

    assert (result.embedded, result.failed) == (1, 1)
    assert result.errors[0].step == "windowing"
    assert set(await _rows(db_session)) == {ok.id}


async def test_a_write_error_rolls_back_its_batch_and_stops_the_run(
    db_session, monkeypatch
) -> None:
    jobs = await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(5)])
    first_two = {jobs[0].id, jobs[1].id}  # read before the rollback expires the objects
    original = EmbeddingRepository.upsert
    calls = 0

    async def failing_second_write(self, records, **kwargs):
        nonlocal calls
        calls += 1
        await original(self, records, **kwargs)  # rows are flushed, then the write fails
        if calls == 2:
            raise RuntimeError("database went away")

    monkeypatch.setattr(EmbeddingRepository, "upsert", failing_second_write)
    fake = FakeEmbedder()
    result = await _embedder_run(db_session, fake, batch=2).run(now=NOW)

    assert result.outcome == "partial_failure"
    assert result.embedded == 2  # the first batch only
    assert [(e.step, e.type) for e in result.errors] == [("write", "RuntimeError")]
    assert len(fake.embed_calls) == 2  # the run stopped: the third batch never ran
    rows = await _rows(db_session)
    assert set(rows) == first_two  # no partial rows from batch 2

    monkeypatch.setattr(EmbeddingRepository, "upsert", original)
    resumed = await _embedder_run(db_session).run(now=NOW)
    assert (resumed.selected, resumed.embedded) == (3, 3)


# --- lock loss -------------------------------------------------------------------------------


class LosingEmbedder(FakeEmbedder):
    """Marks the lock lost during its ``lose_on_call``-th embedding call."""

    def __init__(self, handle: LockHandle, lose_on_call: int) -> None:
        super().__init__()
        self.handle = handle
        self.lose_on_call = lose_on_call

    def embed(self, texts, *, control=None):
        vectors = super().embed(texts, control=control)
        if len(self.embed_calls) == self.lose_on_call:
            self.handle.mark_lost("heartbeat_timeout")
        return vectors


async def test_lock_lost_during_inference_means_that_batch_is_not_written(db_session) -> None:
    jobs = await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(5)])
    handle = LockHandle()
    fake = LosingEmbedder(handle, lose_on_call=2)
    result = await _embedder_run(db_session, fake, batch=2).run(lock=handle, now=NOW)

    assert (result.lock_lost, result.partial_failure, result.outcome) == (
        True,
        True,
        "partial_failure",
    )
    assert result.embedded == 2
    assert [(e.step, e.type) for e in result.errors] == [("lock", "LockLost:heartbeat_timeout")]
    assert set(await _rows(db_session)) == {jobs[0].id, jobs[1].id}
    assert len(fake.embed_calls) == 2  # batch 3 never started


async def test_lock_lost_between_batches_stops_before_the_next_inference(
    db_session, monkeypatch
) -> None:
    await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(4)])
    handle = LockHandle()
    original = EmbeddingRepository.upsert

    async def lose_after_write(self, records, **kwargs):
        await original(self, records, **kwargs)
        handle.mark_lost("not_held")

    monkeypatch.setattr(EmbeddingRepository, "upsert", lose_after_write)
    fake = FakeEmbedder()
    result = await _embedder_run(db_session, fake, batch=2).run(lock=handle, now=NOW)

    assert (result.embedded, result.lock_lost) == (2, True)
    assert len(fake.embed_calls) == 1


async def test_an_already_lost_lock_embeds_nothing(db_session) -> None:
    await _seed(db_session, _job("A"))
    handle = LockHandle()
    handle.mark_lost("heartbeat_failed")
    fake = FakeEmbedder()
    result = await _embedder_run(db_session, fake).run(lock=handle, now=NOW)
    assert (result.selected, result.embedded, result.lock_lost) == (1, 0, True)
    assert fake.embed_calls == []


# --- storage ------------------------------------------------------------------------------------


async def test_deleting_a_job_deletes_its_embedding(db_session) -> None:
    [job] = await _seed(db_session, _job("Backend"))
    await _embedder_run(db_session).run(now=NOW)
    await db_session.delete(job)
    await db_session.commit()
    assert await db_session.scalar(select(func.count()).select_from(JobEmbedding)) == 0


def test_summary_json_has_ids_and_counts_only() -> None:
    from app.services.job_embedder import EmbedError, EmbedJobsResult, build_embed_summary

    result = EmbedJobsResult(
        outcome="partial_failure",
        embedding_version="v",
        selected=3,
        embedded=2,
        failed=1,
        up_to_date=0,
        more_pending=False,
        windows=4,
        truncated_jobs=0,
        window_count_p50=2.0,
        window_count_p95=2.0,
        window_count_max=2,
        lock_lost=False,
        partial_failure=True,
        failed_job_ids=("id-1",),
        errors=(EmbedError(step="inference", type="EmbeddingInferenceError", job_id="id-1"),),
    )
    summary = build_embed_summary(
        trigger="cli",
        result=result,
        final_outcome="partial_failure",
        duration_seconds=1.23456,
        embedding_version="v",
    )
    assert summary["event"] == "job_embed_summary"
    assert summary["failed_job_ids"] == ["id-1"]
    assert summary["duration_seconds"] == 1.235
    json.dumps(summary)


# --- review-and-harden pass (step 3) ----------------------------------------------------------


class TokenizerCrash(FakeEmbedder):
    """The tokenizer raises for any text containing ``CRASHME`` (message quotes the input)."""

    def count_tokens(self, text):
        if "CRASHME" in text:
            raise RuntimeError(f"tokenizer exploded on {text!r}")
        return super().count_tokens(text)


async def test_a_tokenizer_error_fails_only_that_job(db_session, caplog) -> None:
    crash, good = await _seed(
        db_session,
        _job("CRASHME", published_days_ago=1),  # newest: processed first
        _job("Good", published_days_ago=2),
    )
    crash_id, good_id = crash.id, good.id
    with caplog.at_level(logging.INFO):
        result = await _embedder_run(db_session, TokenizerCrash()).run(now=NOW)

    assert result.outcome == "partial_failure"
    assert (result.embedded, result.failed) == (1, 1)
    assert result.failed_job_ids == (str(crash_id),)
    assert [(e.step, e.type, e.job_id) for e in result.errors] == [
        ("windowing", "RuntimeError", str(crash_id))
    ]
    assert set(await _rows(db_session)) == {good_id}  # the following job still embedded
    assert "exploded" not in caplog.text and SENTINEL not in caplog.text

    retry = await _embedder_run(db_session).run(now=NOW)  # still eligible
    assert (retry.selected, retry.embedded) == (1, 1)


class _Interrupt(BaseException):
    pass


async def test_a_base_exception_while_windowing_is_not_swallowed(db_session) -> None:
    await _seed(db_session, _job("Backend"))

    class Interrupting(FakeEmbedder):
        def count_tokens(self, text):
            raise _Interrupt

    with pytest.raises(_Interrupt):
        await _embedder_run(db_session, Interrupting()).run(now=NOW)
    assert await _rows(db_session) == {}


class SlowTokenizer(FakeEmbedder):
    """Each token count sleeps briefly, and records the thread it ran on."""

    def __init__(self, delay: float = 0.02) -> None:
        super().__init__()
        self.delay = delay
        self.threads: set[int] = set()

    def count_tokens(self, text):
        self.threads.add(threading.get_ident())
        time.sleep(self.delay)
        return super().count_tokens(text)


async def test_windowing_does_not_block_the_event_loop_or_the_heartbeat(db_session) -> None:
    await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(4)])
    fake = SlowTokenizer()
    conn = FakeConnection()
    ticks: list[float] = []
    stop = asyncio.Event()

    async def ticker() -> None:
        while not stop.is_set():
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)

    ticking = asyncio.create_task(ticker())
    started = time.monotonic()
    try:
        async with advisory_lock(_connector(conn), heartbeat_seconds=0.05) as handle:
            result = await _embedder_run(db_session, fake).run(lock=handle, now=NOW)
    finally:
        stop.set()
        await ticking
    elapsed = time.monotonic() - started

    assert result.embedded == 4 and not result.lock_lost
    assert elapsed > 0.3  # windowing really took a while
    assert threading.get_ident() not in fake.threads  # never tokenized on the loop thread
    gaps = [later - earlier for earlier, later in zip(ticks, ticks[1:], strict=False)]
    assert max(gaps) < 0.25, max(gaps)  # the loop kept running throughout
    heartbeats = [q for q, _ in conn.queries if "pg_locks" in q]
    assert len(heartbeats) >= 3  # the lock heartbeat kept checking during windowing


async def test_a_write_failure_during_the_job_by_job_retry_stops_the_run(
    db_session, monkeypatch
) -> None:
    a, poisoned, c, d = await _seed(
        db_session,
        _job("A", published_days_ago=1),
        _job("Bad", published_days_ago=2, description=f"POISON {SENTINEL}"),
        _job("C", published_days_ago=3),
        _job("D", published_days_ago=4),
    )
    a_id, bad_id = a.id, poisoned.id
    original = EmbeddingRepository.upsert
    calls = 0

    async def failing_second_write(self, records, **kwargs):
        nonlocal calls
        calls += 1
        await original(self, records, **kwargs)
        if calls == 2:  # C's own write, after A's succeeded and Bad failed inference
            raise RuntimeError("database went away")

    monkeypatch.setattr(EmbeddingRepository, "upsert", failing_second_write)
    fake = PoisonEmbedder("POISON")
    result = await _embedder_run(db_session, fake, batch=10).run(now=NOW)

    assert result.outcome == "partial_failure"
    assert result.embedded == 1  # only A was committed
    assert result.failed == 1 and result.failed_job_ids == (str(bad_id),)
    assert [(e.step, e.type) for e in result.errors] == [
        ("inference", "EmbeddingInferenceError"),
        ("write", "RuntimeError"),
    ]
    assert set(await _rows(db_session)) == {a_id}  # A persisted on its own; C rolled back
    # The run stopped: D was never embedded. (PoisonEmbedder records only the calls
    # that succeeded: A's and C's; the batch call and Bad's raised.)
    assert [call[0].split()[0] for call in fake.embed_calls] == ["A", "C"]

    monkeypatch.setattr(EmbeddingRepository, "upsert", original)
    resumed = await _embedder_run(db_session).run(now=NOW)  # Bad, C and D stay eligible
    assert (resumed.selected, resumed.embedded, resumed.up_to_date) == (3, 3, 1)


async def test_cancellation_mid_write_rolls_back_that_batch_and_releases_the_lock(
    db_session, monkeypatch
) -> None:
    jobs = await _seed(db_session, *[_job(f"J{i}", published_days_ago=i) for i in range(4)])
    first_two = {jobs[0].id, jobs[1].id}
    original = EmbeddingRepository.upsert
    in_second_write = asyncio.Event()
    calls = 0

    async def blocking_second_write(self, records, **kwargs):
        nonlocal calls
        calls += 1
        await original(self, records, **kwargs)  # rows are flushed in the open transaction
        if calls == 2:
            in_second_write.set()
            await asyncio.sleep(3600)  # cancelled here, mid-transaction

    monkeypatch.setattr(EmbeddingRepository, "upsert", blocking_second_write)
    conn = FakeConnection()

    async def locked_run():
        async with advisory_lock(_connector(conn), heartbeat_seconds=60) as handle:
            return await _embedder_run(db_session, batch=2).run(lock=handle, now=NOW)

    task = asyncio.create_task(locked_run())
    await asyncio.wait_for(in_second_write.wait(), timeout=10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Lock released and its connection closed.
    assert any("pg_advisory_unlock" in q for q, _ in conn.queries)
    assert conn.closed
    # The first batch stays committed; the cancelled second batch rolled back.
    assert set(await _rows(db_session)) == first_two

    monkeypatch.setattr(EmbeddingRepository, "upsert", original)
    resumed = await _embedder_run(db_session).run(now=NOW)
    assert (resumed.selected, resumed.embedded, resumed.up_to_date) == (2, 2, 2)


class BlockingTokenizer(FakeEmbedder):
    """Windowing blocks until ``release`` is set; records when its thread finished."""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished_at: float | None = None

    def count_tokens(self, text):
        self.entered.set()
        self.release.wait(timeout=10)
        self.finished_at = time.monotonic()
        return super().count_tokens(text)


class TimedConnection(FakeConnection):
    closed_at: float | None = None

    async def close(self, *, timeout=None):
        await super().close(timeout=timeout)
        self.closed_at = time.monotonic()


async def test_cancellation_during_windowing_waits_for_the_thread_before_releasing(
    db_session,
) -> None:
    await _seed(db_session, _job("Backend"))
    fake = BlockingTokenizer()
    conn = TimedConnection()

    async def locked_run():
        async with advisory_lock(_connector(conn), heartbeat_seconds=60) as handle:
            return await _embedder_run(db_session, fake).run(lock=handle, now=NOW)

    task = asyncio.create_task(locked_run())
    assert await asyncio.to_thread(fake.entered.wait, 10)
    task.cancel()
    await asyncio.sleep(0.2)
    assert not task.done()  # still waiting for the windowing thread
    assert not conn.closed  # so the lock is still held
    fake.release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conn.closed and conn.closed_at >= fake.finished_at  # released only afterwards
    assert await _rows(db_session) == {}
