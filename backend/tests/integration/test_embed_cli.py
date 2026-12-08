"""CLI: ``python -m app.cli embed-jobs`` and ``sync --embed`` (fake embedder, SQLite)."""

from __future__ import annotations

import argparse
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import cli
from app.core.database import create_db_engine
from app.models.embedding import JobEmbedding
from app.models.job import JobPosting
from app.services.embeddings.errors import EmbeddingUnavailable
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.sync_lock import in_process_lock
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from tests.fakes.embedder import FakeEmbedder
from tests.integration.test_sync_contract import FakeFeed, RecordingSleeper, feed_of
from tests.integration.test_sync_entrypoints import _cfg, _client_factory

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SENTINEL = "SENTINEL-CLI-TEXT-91b2"


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


@pytest.fixture
async def session_factory(migrated_db_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_db_engine(migrated_db_url)
    yield async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


async def _seed_jobs(factory, taxonomy: SkillTaxonomy, count: int = 3) -> None:
    async with factory() as session:
        for i in range(count):
            session.add(
                JobPosting(
                    id=uuid.uuid4(),
                    external_id=f"job-{i}",
                    content_hash=uuid.uuid4().hex * 2,
                    source="arbeitnow",
                    title=f"Python Developer {i}",
                    company="Acme",
                    url=f"https://example.test/{i}",
                    description_clean=f"Python and FastAPI services. {SENTINEL}",
                    required_skills=["python"],
                    preferred_skills=[],
                    first_seen_at=NOW,
                    last_seen_at=NOW,
                    expires_at=NOW + timedelta(days=30),
                    is_expired=False,
                    normalization_version=NORMALIZATION_VERSION,
                    taxonomy_version=taxonomy.version,
                )
            )
        await session.commit()


async def _count(factory) -> int:
    async with factory() as session:
        return await session.scalar(select(func.count()).select_from(JobEmbedding))


def _embed_args(max_jobs: int = 100) -> argparse.Namespace:
    return argparse.Namespace(command="embed-jobs", max_jobs=max_jobs)


def _sync_args(*, embed: bool) -> argparse.Namespace:
    return argparse.Namespace(command="sync", max_pages=10, start_page=1, embed=embed)


def _summaries(caplog, event: str) -> list[dict]:
    out = []
    for record in caplog.records:
        if record.name == "app.sync.summary":
            body = json.loads(record.getMessage())
            if body["event"] == event:
                out.append(body)
    return out


def _unavailable():
    raise EmbeddingUnavailable("embedding model unusable (files): onnx/model.onnx missing")


class CountingLock:
    """Wraps the in-process lock and counts acquisitions."""

    def __init__(self) -> None:
        self.acquired = 0

    def __call__(self, _cfg):
        @asynccontextmanager
        async def held():
            async with in_process_lock() as handle:
                self.acquired += 1
                yield handle

        return held()


# --- embed-jobs ----------------------------------------------------------------------------


async def test_embed_jobs_prints_json_and_exits_0(
    session_factory, taxonomy, capsys, caplog
) -> None:
    await _seed_jobs(session_factory, taxonomy)
    with caplog.at_level(logging.INFO, logger="app"):
        code = await cli.embed_jobs_command(
            _embed_args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            embedder_provider=FakeEmbedder,
        )
    assert code == cli.EXIT_OK
    out = capsys.readouterr().out
    body = json.loads(out)
    assert (body["outcome"], body["embedded"], body["failed"]) == ("completed", 3, 0)
    assert await _count(session_factory) == 3
    [summary] = _summaries(caplog, "job_embed_summary")
    assert (summary["trigger"], summary["final_outcome"]) == ("cli", "completed")
    assert SENTINEL not in out and SENTINEL not in caplog.text


async def test_embed_jobs_exits_75_when_the_lock_is_held(
    session_factory, taxonomy, capsys, caplog
) -> None:
    await _seed_jobs(session_factory, taxonomy)
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        async with in_process_lock():
            code = await cli.embed_jobs_command(
                _embed_args(),
                _cfg(),
                session_factory=session_factory,
                taxonomy=taxonomy,
                embedder_provider=FakeEmbedder,
            )
    assert code == cli.EXIT_LOCKED
    assert capsys.readouterr().out.strip() == "skipped: sync in progress"
    assert await _count(session_factory) == 0
    [summary] = _summaries(caplog, "job_embed_summary")
    assert summary["final_outcome"] == "skipped_lock_held"


async def test_embed_jobs_exits_78_when_the_model_is_unusable(
    session_factory, taxonomy, caplog
) -> None:
    await _seed_jobs(session_factory, taxonomy)
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.embed_jobs_command(
            _embed_args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            embedder_provider=_unavailable,
        )
    assert code == cli.EXIT_CONFIG
    assert await _count(session_factory) == 0
    [summary] = _summaries(caplog, "job_embed_summary")
    assert summary["final_outcome"] == "config_error"


async def test_embed_jobs_partial_failure_exits_1(session_factory, taxonomy) -> None:
    await _seed_jobs(session_factory, taxonomy)

    class Failing(FakeEmbedder):
        def embed(self, texts, *, control=None):
            raise RuntimeError("boom")

    code = await cli.embed_jobs_command(
        _embed_args(),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        embedder_provider=Failing,
    )
    assert code == cli.EXIT_INCOMPLETE
    assert await _count(session_factory) == 0


def test_embed_jobs_default_cap_comes_from_settings() -> None:
    parser = cli.build_parser(_cfg(EMBEDDING_MAX_JOBS_PER_RUN=7))
    assert parser.parse_args(["embed-jobs"]).max_jobs == 7
    assert parser.parse_args(["sync"]).embed is False
    assert parser.parse_args(["sync", "--embed"]).embed is True


# --- sync --embed ------------------------------------------------------------------------------


async def test_sync_embed_runs_both_steps_under_one_lock_hold(
    session_factory, taxonomy, capsys, caplog
) -> None:
    lock = CountingLock()
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.sync_command(
            _sync_args(embed=True),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=_client_factory(FakeFeed(feed_of(2))),
            sleep=RecordingSleeper(),
            lock=lock,
            embedder_provider=FakeEmbedder,
        )
    assert code == cli.EXIT_OK
    assert lock.acquired == 1
    body = json.loads(capsys.readouterr().out)
    assert body["sync"]["outcome"] == "feed_end_reached"
    assert body["sync"]["inserted"] == 4
    assert (body["embed"]["outcome"], body["embed"]["embedded"]) == ("completed", 4)
    assert await _count(session_factory) == 4
    [sync_summary] = _summaries(caplog, "job_sync_summary")
    [embed_summary] = _summaries(caplog, "job_embed_summary")
    assert sync_summary["final_outcome"] == "feed_end_reached"
    assert embed_summary["trigger"] == "sync"


async def test_sync_embed_with_an_unusable_model_keeps_the_sync_result(
    session_factory, taxonomy, capsys, caplog
) -> None:
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.sync_command(
            _sync_args(embed=True),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=_client_factory(FakeFeed(feed_of(1))),
            sleep=RecordingSleeper(),
            embedder_provider=_unavailable,
        )
    assert code == cli.EXIT_CONFIG
    body = json.loads(capsys.readouterr().out)
    assert body["sync"]["inserted"] == 2  # the sync's work and result are kept
    assert body["embed"] == {"error": "EmbeddingUnavailable"}
    [sync_summary] = _summaries(caplog, "job_sync_summary")
    [embed_summary] = _summaries(caplog, "job_embed_summary")
    assert sync_summary["final_outcome"] == "feed_end_reached"
    assert embed_summary["final_outcome"] == "config_error"


async def test_sync_without_embed_never_loads_the_model(session_factory, taxonomy, capsys) -> None:
    def must_not_load():
        raise AssertionError("the model must not be loaded without --embed")

    code = await cli.sync_command(
        _sync_args(embed=False),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        client_factory=_client_factory(FakeFeed(feed_of(1))),
        sleep=RecordingSleeper(),
        embedder_provider=must_not_load,
    )
    assert code == cli.EXIT_OK
    assert "sync" not in json.loads(capsys.readouterr().out)  # the plain sync JSON, as before
    assert await _count(session_factory) == 0


async def test_cli_main_dispatches_embed_jobs(monkeypatch) -> None:
    seen = {}

    async def fake_command(args, cfg, **_):
        seen["max_jobs"] = args.max_jobs
        return 0

    monkeypatch.setattr(cli, "embed_jobs_command", fake_command)
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    assert await _run_main(["embed-jobs", "--max-jobs", "5"]) == 0
    assert seen == {"max_jobs": 5}


async def _run_main(argv: list[str]) -> int:
    import asyncio

    return await asyncio.to_thread(cli.main, argv, _cfg())
