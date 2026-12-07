"""Logging setup used by the CLI and the web app (not by other tests)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator

import pytest

from app.core.app_logging import SUMMARY_LOGGER, configure_logging
from app.services.job_sync import emit_sync_summary


def _ours(logger: logging.Logger) -> list[logging.Handler]:
    return [h for h in logger.handlers if getattr(h, "_devready_handler", False)]


@pytest.fixture
def configured(capsys: pytest.CaptureFixture[str]) -> Iterator[None]:
    """Configure logging with stderr captured, then remove the handlers again."""
    loggers = [logging.getLogger("app"), logging.getLogger(SUMMARY_LOGGER)]
    levels = [lg.level for lg in loggers]
    _remove_ours(loggers)  # e.g. left by a test that ran the app's startup
    configure_logging()
    try:
        yield
    finally:
        _remove_ours(loggers)
        for lg, level in zip(loggers, levels, strict=True):
            lg.setLevel(level)


def _remove_ours(loggers: list[logging.Logger]) -> None:
    for lg in loggers:
        for handler in _ours(lg):
            lg.removeHandler(handler)


def test_summary_is_written_as_one_bare_json_line(configured, capsys) -> None:
    emit_sync_summary(
        trigger="cli",
        result=None,
        final_outcome="skipped_lock_held",
        duration_seconds=0.25,
        taxonomy_version="abc",
    )
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 1  # not repeated by the text handler
    summary = json.loads(lines[0])
    assert summary["event"] == "job_sync_summary"
    assert summary["final_outcome"] == "skipped_lock_held"


def test_other_app_logs_are_plain_text(configured, capsys) -> None:
    logging.getLogger("app.services.job_ingestor").info("hello")
    err = capsys.readouterr().err
    assert "INFO app.services.job_ingestor: hello" in err


def test_configure_logging_is_idempotent(configured) -> None:
    configure_logging()
    assert len(_ours(logging.getLogger("app"))) == 1
    assert len(_ours(logging.getLogger(SUMMARY_LOGGER))) == 1
