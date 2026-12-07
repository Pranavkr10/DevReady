"""Logging setup for the CLI and the web app.

Nothing is configured on import. ``configure_logging()`` is called by the
entry points (``python -m app.cli`` and the FastAPI lifespan), never by tests,
which capture records through pytest's ``caplog``.

- ``app.sync.summary``: one JSON object per line on stderr, nothing else on
  the line, so a log collector can parse it as is.
- Every other ``app.*`` logger: ``time level logger: message`` on stderr.

Both handlers sit below the ``app`` logger and records still propagate to the
root logger, so a host that configures root logging also receives them.
"""

from __future__ import annotations

import logging
import sys

SUMMARY_LOGGER = "app.sync.summary"
_MARKER = "_devready_handler"


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever ``sys.stderr`` is at the time of each record."""

    def __init__(self) -> None:
        super().__init__(sys.stderr)

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


class _ExcludeSummary(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name != SUMMARY_LOGGER


def configure_logging(level: int = logging.INFO) -> None:
    """Attach the stderr handlers once; calling it again does nothing."""
    app_logger = logging.getLogger("app")
    if any(getattr(h, _MARKER, False) for h in app_logger.handlers):
        return
    app_logger.setLevel(level)

    text = _StderrHandler()
    text.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    text.addFilter(_ExcludeSummary())
    setattr(text, _MARKER, True)
    app_logger.addHandler(text)

    summary = _StderrHandler()
    summary.setFormatter(logging.Formatter("%(message)s"))
    setattr(summary, _MARKER, True)
    summary_logger = logging.getLogger(SUMMARY_LOGGER)
    summary_logger.setLevel(logging.INFO)
    summary_logger.addHandler(summary)
