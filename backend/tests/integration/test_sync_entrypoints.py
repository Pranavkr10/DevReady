"""Sync entry points: POST /api/v1/jobs/sync, `python -m app.cli sync`, scheduler guard.

The page limits below are arbitrary test values set through settings; the
provisional JOB_SYNC_* defaults are never asserted.
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from httpx import ASGITransport
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import cli
from app.api.deps import get_job_client
from app.core.config import Settings, settings
from app.core.database import create_db_engine, get_db_session
from app.core.exceptions import APIRateLimitError, ConfigurationError, ExternalAPIError
from app.main import app, check_scheduler_config
from app.services.job_ingestor import NORMALIZATION_VERSION
from app.services.job_sync import run_job_sync
from app.services.sync_lock import SyncAlreadyRunning, in_process_lock
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from tests.integration.test_sync_contract import FakeFeed, RecordingSleeper, feed_of

SYNC_HEADERS = {"X-Sync-Token": "test-secret-key"}
RESPONSE_FIELDS = {
    "source",
    "outcome",
    "pages_fetched",
    "raw_items_fetched",
    "unique_jobs",
    "duplicates_skipped",
    "inserted",
    "refreshed",
    "content_changed",
    "reposts_merged",
    "expired",
    "cap_reached",
    "rate_limited",
    "truncated",
    "partial_failure",
    "lock_lost",
    "errors",
}


def _summaries(caplog: pytest.LogCaptureFixture) -> list[dict]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "app.sync.summary"]


@pytest.fixture
async def session_factory(migrated_db_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_db_engine(migrated_db_url)
    yield async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def feed() -> FakeFeed:
    return FakeFeed(feed_of(4))


@pytest.fixture
async def http(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
    feed: FakeFeed,
) -> AsyncIterator[httpx.AsyncClient]:
    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    async def override_job_client() -> AsyncIterator[FakeFeed]:
        yield feed

    monkeypatch.setattr(settings, "JOB_SYNC_API_KEY", "test-secret-key")
    monkeypatch.setattr(settings, "JOB_SYNC_MANUAL_MAX_PAGES", 2)
    monkeypatch.setattr(settings, "JOB_SYNC_PAGE_DELAY_SECONDS", 0.0)
    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_job_client] = override_job_client
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_job_client, None)


# --- HTTP endpoint ----------------------------------------------------------------


async def test_endpoint_defaults_to_the_manual_page_limit(http, feed) -> None:
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == RESPONSE_FIELDS
    assert feed.calls == [1, 2]
    assert body["outcome"] == "cap_reached"
    assert body["cap_reached"] is True
    assert body["truncated"] is True
    assert (body["raw_items_fetched"], body["unique_jobs"], body["inserted"]) == (4, 4, 4)


async def test_endpoint_rejects_more_pages_than_the_manual_limit(http, feed) -> None:
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS, json={"max_pages": 3})
    assert resp.status_code == 422
    assert "app.cli sync" in resp.json()["detail"]
    assert feed.calls == []


async def test_endpoint_returns_409_while_another_sync_holds_the_lock(http, feed) -> None:
    async with in_process_lock():
        resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)
    assert resp.status_code == 409
    assert resp.json() == {"detail": "job_sync_in_progress"}
    assert feed.calls == []

    # Released afterwards.
    assert (await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)).status_code == 200


async def test_endpoint_reports_a_rate_limit_in_the_body(http, feed, monkeypatch) -> None:
    rate_limited = FakeFeed(
        feed_of(4), failures={2: APIRateLimitError("Too many requests", provider="Arbeitnow")}
    )

    async def override_job_client() -> AsyncIterator[FakeFeed]:
        yield rate_limited

    monkeypatch.setitem(app.dependency_overrides, get_job_client, override_job_client)
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)

    assert resp.status_code == 200
    body = resp.json()
    assert body["outcome"] == "rate_limited"
    assert (body["rate_limited"], body["truncated"], body["partial_failure"]) == (True, True, False)
    assert body["errors"] == [
        {"page": 2, "type": "APIRateLimitError", "message": "Too many requests"}
    ]


@pytest.mark.parametrize(
    "error",
    [
        ExternalAPIError("Bad gateway", provider="Arbeitnow", status_code=502),
        APIRateLimitError("Too many requests", provider="Arbeitnow"),
    ],
    ids=["api-error", "rate-limit"],
)
async def test_endpoint_returns_502_when_the_first_page_fails(
    http, monkeypatch, caplog, error
) -> None:
    failing = FakeFeed(feed_of(2), failures={1: error})

    async def override_job_client() -> AsyncIterator[FakeFeed]:
        yield failing

    monkeypatch.setitem(app.dependency_overrides, get_job_client, override_job_client)
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)

    assert resp.status_code == 502
    assert resp.json() == {"detail": f"External job sync failed: {error}"}
    assert failing.calls == [1]
    summary = _summaries(caplog)[-1]
    assert summary["trigger"] == "http"
    assert summary["pages_fetched"] == 0
    assert summary["errors"][0]["page"] == 1


async def test_endpoint_emits_one_json_summary(http, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)
    assert resp.status_code == 200
    summaries = _summaries(caplog)
    assert len(summaries) == 1
    assert summaries[0]["trigger"] == "http"
    assert summaries[0]["final_outcome"] == resp.json()["outcome"]


async def test_endpoint_returns_503_for_an_unusable_lock_url(http, monkeypatch) -> None:
    pooled = "postgresql://u:npg_FAKE@ep-example-pooler.aws.neon.tech/db"
    monkeypatch.setattr(settings, "DATABASE_MIGRATION_URL", SecretStr(pooled))
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)
    assert resp.status_code == 503
    assert "npg_FAKE" not in resp.text


# --- CLI ------------------------------------------------------------------------------


def _cfg(**values) -> Settings:
    base = Settings(_env_file=None).model_dump()
    base.update(
        {
            "DATABASE_URL": SecretStr("sqlite+aiosqlite:///./unused.db"),
            "DATABASE_MIGRATION_URL": None,
            "JOB_SYNC_PAGE_DELAY_SECONDS": 0.0,
        }
    )
    base.update(values)
    return Settings.model_construct(**base)


def _client_factory(feed: FakeFeed):
    @asynccontextmanager
    async def factory() -> AsyncIterator[FakeFeed]:
        yield feed

    return factory


def _args(max_pages: int = 10, start_page: int = 1) -> argparse.Namespace:
    return argparse.Namespace(command="sync", max_pages=max_pages, start_page=start_page)


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


async def test_cli_sync_prints_json_and_exits_0(session_factory, taxonomy, capsys) -> None:
    feed = FakeFeed(feed_of(3))
    code = await cli.sync_command(
        _args(),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        client_factory=_client_factory(feed),
        sleep=RecordingSleeper(),
    )
    assert code == cli.EXIT_OK
    body = json.loads(capsys.readouterr().out)
    assert set(body) == RESPONSE_FIELDS
    assert body["outcome"] == "feed_end_reached"
    assert body["unique_jobs"] == 6


async def test_cli_cap_reached_still_exits_0(session_factory, taxonomy) -> None:
    code = await cli.sync_command(
        _args(max_pages=2),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        client_factory=_client_factory(FakeFeed(feed_of(5))),
        sleep=RecordingSleeper(),
    )
    assert code == cli.EXIT_OK


async def test_cli_rate_limited_exits_1(session_factory, taxonomy) -> None:
    feed = FakeFeed(feed_of(3), failures={2: APIRateLimitError("429", provider="Arbeitnow")})
    code = await cli.sync_command(
        _args(),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        client_factory=_client_factory(feed),
        sleep=RecordingSleeper(),
    )
    assert code == cli.EXIT_INCOMPLETE


async def test_cli_exits_75_when_the_lock_is_held(session_factory, taxonomy, capsys) -> None:
    feed = FakeFeed(feed_of(1))
    async with in_process_lock():
        code = await cli.sync_command(
            _args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=_client_factory(feed),
        )
    assert code == cli.EXIT_LOCKED == 75
    out, err = capsys.readouterr()
    assert out.strip() == "skipped: sync in progress"  # one line, no traceback
    assert "Traceback" not in out + err
    assert feed.calls == []


async def test_run_job_sync_with_the_lock_held_fetches_nothing(
    session_factory, taxonomy, caplog
) -> None:
    feed = FakeFeed(feed_of(3))
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        async with in_process_lock():
            with pytest.raises(SyncAlreadyRunning):
                await run_job_sync(
                    cfg=_cfg(),
                    session_factory=session_factory,
                    taxonomy=taxonomy,
                    max_pages=10,
                    client_factory=_client_factory(feed),
                )
    assert feed.calls == []
    summary = _summaries(caplog)[-1]
    assert summary["final_outcome"] == "skipped_lock_held"
    assert summary["pages_fetched"] == 0
    assert summary["outcome"] is None


async def test_cli_summary_has_the_result_fields_and_versions_but_no_job_text(
    session_factory, taxonomy, caplog
) -> None:
    feed = FakeFeed(feed_of(2))
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.sync_command(
            _args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=_client_factory(feed),
            sleep=RecordingSleeper(),
        )
    assert code == cli.EXIT_OK
    [record] = [r for r in caplog.records if r.name == "app.sync.summary"]
    summary = json.loads(record.getMessage())
    assert RESPONSE_FIELDS <= set(summary)
    assert summary["trigger"] == "cli"
    assert summary["final_outcome"] == "feed_end_reached"
    assert summary["normalization_version"] == NORMALIZATION_VERSION
    assert summary["taxonomy_version"] == taxonomy.version
    assert summary["duration_seconds"] >= 0
    assert summary["raw_items_fetched"] == summary["unique_jobs"] + summary["duplicates_skipped"]
    assert "Python and FastAPI" not in record.getMessage()  # no descriptions


async def test_cli_exits_78_on_lock_configuration_error(session_factory, taxonomy) -> None:
    @asynccontextmanager
    async def broken_lock(_cfg: Settings) -> AsyncIterator[None]:
        raise ConfigurationError("pooled URL")
        yield  # pragma: no cover

    code = await cli.sync_command(
        _args(),
        _cfg(),
        session_factory=session_factory,
        taxonomy=taxonomy,
        lock=broken_lock,
    )
    assert code == cli.EXIT_CONFIG


async def test_cli_exits_70_when_the_run_crashes(session_factory, taxonomy, caplog, capsys) -> None:
    @asynccontextmanager
    async def unreachable() -> AsyncIterator[FakeFeed]:
        raise OSError("connection refused")
        yield  # pragma: no cover

    with caplog.at_level(logging.INFO, logger="app"):
        code = await cli.sync_command(
            _args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=unreachable,
        )
    assert code == cli.EXIT_CRASH == 70
    assert "error: OSError" in capsys.readouterr().err
    summaries = _summaries(caplog)
    assert [s["final_outcome"] for s in summaries] == ["error"]  # exactly one summary
    assert any(r.exc_info for r in caplog.records if r.name == "app.cli")


async def test_cli_setup_failure_still_emits_a_summary(taxonomy, caplog, monkeypatch) -> None:
    from app.core import database

    def broken_factory():
        raise ConfigurationError("bad DATABASE_URL")

    monkeypatch.setattr(database, "get_session_factory", broken_factory)
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.sync_command(_args(), _cfg(), taxonomy=taxonomy)
    assert code == cli.EXIT_CONFIG
    [summary] = _summaries(caplog)
    assert summary["final_outcome"] == "config_error"
    assert summary["trigger"] == "cli"
    assert summary["taxonomy_version"] == taxonomy.version


def test_cli_default_page_cap_comes_from_settings() -> None:
    parser = cli.build_parser(_cfg(JOB_SYNC_MAX_PAGES=7))
    assert parser.parse_args(["sync"]).max_pages == 7
    assert parser.parse_args(["sync", "--max-pages", "2"]).max_pages == 2
    with pytest.raises(SystemExit):
        parser.parse_args(["sync", "--max-pages", "0"])


async def test_scheduler_skips_a_run_when_the_lock_is_held() -> None:
    from app.services.job_scheduler import PeriodicJobSync

    async def locked_out():
        raise SyncAlreadyRunning()

    scheduler = PeriodicJobSync(locked_out, interval_seconds=60)
    assert await scheduler.run_once() is None
    assert scheduler.runs_failed == 0


# --- production guard for the in-process scheduler ---------------------------------


def test_in_process_scheduler_is_refused_in_production(monkeypatch) -> None:
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "JOB_SYNC_INTERVAL_MINUTES", 360)
    with pytest.raises(ConfigurationError):
        check_scheduler_config()

    monkeypatch.setattr(settings, "JOB_SYNC_INTERVAL_MINUTES", 0)
    check_scheduler_config()  # off is fine


# --- lost sync lock (P1) ------------------------------------------------------------------------


def _losing_lock(lose_after_entry: bool):
    from app.services.sync_lock import LockHandle

    handle = LockHandle()

    @asynccontextmanager
    async def lock(_cfg: Settings) -> AsyncIterator[LockHandle]:
        if lose_after_entry:
            handle.mark_lost("heartbeat_failed")
        yield handle

    return lock, handle


async def test_cli_reports_a_lost_lock_and_exits_1(session_factory, taxonomy, caplog) -> None:
    from tests.integration.test_sync_contract import LosingFeed

    lock, handle = _losing_lock(lose_after_entry=False)
    feed = LosingFeed(feed_of(3), handle, lose_at_page=2)
    with caplog.at_level(logging.INFO, logger="app.sync.summary"):
        code = await cli.sync_command(
            _args(),
            _cfg(),
            session_factory=session_factory,
            taxonomy=taxonomy,
            client_factory=_client_factory(feed),
            lock=lock,
            sleep=RecordingSleeper(),
        )
    assert code == cli.EXIT_INCOMPLETE == 1
    summary = _summaries(caplog)[-1]
    assert summary["lock_lost"] is True
    assert summary["final_outcome"] == "partial_failure"


async def test_endpoint_reports_a_lost_lock_in_the_body(http, monkeypatch) -> None:
    from app.services import sync_lock
    from tests.integration.test_sync_contract import LosingFeed

    lock, handle = _losing_lock(lose_after_entry=False)
    monkeypatch.setattr(sync_lock, "in_process_lock", lambda: lock(None))
    losing = LosingFeed(feed_of(4), handle, lose_at_page=2)

    async def override_job_client() -> AsyncIterator[FakeFeed]:
        yield losing

    monkeypatch.setitem(app.dependency_overrides, get_job_client, override_job_client)
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)

    assert resp.status_code == 200
    body = resp.json()
    assert (body["lock_lost"], body["partial_failure"], body["truncated"]) == (True, True, True)
    assert body["errors"][0]["type"] == "LockLost"


async def test_a_lock_lost_before_page_one_is_not_a_502(http, monkeypatch) -> None:
    from app.services import sync_lock

    lock, _ = _losing_lock(lose_after_entry=True)
    monkeypatch.setattr(sync_lock, "in_process_lock", lambda: lock(None))
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)

    assert resp.status_code == 200  # not an upstream failure
    body = resp.json()
    assert body["pages_fetched"] == 0 and body["lock_lost"] is True
    assert [e["type"] for e in body["errors"]] == ["LockLost"]


async def test_a_healthy_endpoint_run_reports_lock_lost_false(http) -> None:
    resp = await http.post("/api/v1/jobs/sync", headers=SYNC_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["lock_lost"] is False
