"""Command-line entry points: ``python -m app.cli sync``.

``sync`` runs one full job sync, the scheduled path for ingestion (cron every
6 hours). It prints the result as JSON on stdout.

Exit codes:

- 0: the run finished (``feed_end_reached`` or ``cap_reached``);
- 1: the run stopped early (``rate_limited`` or ``partial_failure``); the
  pages already written are kept;
- 70 (EX_SOFTWARE): unexpected error before or around the run, e.g. the
  database cannot be reached; the traceback goes to stderr;
- 75 (EX_TEMPFAIL): skipped, another sync holds the lock;
- 78 (EX_CONFIG): configuration error, e.g. a pooled URL for the lock.

Every run also logs one JSON summary line on stderr (``app.sync.summary``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from collections.abc import Sequence
from typing import Any

from app.core.app_logging import configure_logging
from app.core.config import Settings, settings
from app.core.exceptions import ConfigurationError
from app.services.job_sync import emit_sync_summary, run_job_sync
from app.services.sync_lock import SyncAlreadyRunning

logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_INCOMPLETE = 1
EXIT_CRASH = 70
EXIT_LOCKED = 75
EXIT_CONFIG = 78


def build_parser(cfg: Settings) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="Run one job sync and print its result as JSON.")
    sync.add_argument(
        "--max-pages",
        type=_positive_int,
        default=cfg.JOB_SYNC_MAX_PAGES,
        help=f"Page cap (default JOB_SYNC_MAX_PAGES = {cfg.JOB_SYNC_MAX_PAGES}).",
    )
    sync.add_argument("--start-page", type=_positive_int, default=1)
    return parser


async def sync_command(args: argparse.Namespace, cfg: Settings, **overrides: Any) -> int:
    """Run the ``sync`` command; ``overrides`` go to ``run_job_sync`` (tests).

    ``run_job_sync`` logs the summary once it starts; a failure while setting
    up (session factory, taxonomy) logs one here instead.
    """
    started_at = time.monotonic()
    run_started = False
    try:
        if "session_factory" not in overrides:
            from app.core.database import get_session_factory

            overrides["session_factory"] = get_session_factory()
        if "taxonomy" not in overrides:
            from app.api.deps import get_skill_taxonomy

            overrides["taxonomy"] = get_skill_taxonomy()

        run_started = True
        result = await run_job_sync(
            cfg=cfg,
            max_pages=args.max_pages,
            start_page=args.start_page,
            **overrides,
        )
    except SyncAlreadyRunning:
        print("skipped: sync in progress")
        return EXIT_LOCKED
    except ConfigurationError as exc:
        if not run_started:
            _setup_failure_summary("config_error", started_at, overrides)
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except Exception as exc:
        if not run_started:
            _setup_failure_summary("error", started_at, overrides)
        logger.exception("Job sync crashed")
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return EXIT_CRASH

    from app.api.v1.jobs import to_sync_response

    print(json.dumps(to_sync_response(result).model_dump(), indent=2))
    if result.outcome in ("rate_limited", "partial_failure"):
        return EXIT_INCOMPLETE
    return EXIT_OK


def main(argv: Sequence[str] | None = None, cfg: Settings = settings) -> int:
    args = build_parser(cfg).parse_args(argv)
    configure_logging()
    if args.command == "sync":
        return asyncio.run(sync_command(args, cfg))
    return 2  # unreachable: argparse rejects unknown commands


def _setup_failure_summary(final_outcome: str, started_at: float, overrides: dict) -> None:
    taxonomy = overrides.get("taxonomy")
    emit_sync_summary(
        trigger="cli",
        result=None,
        final_outcome=final_outcome,
        duration_seconds=time.monotonic() - started_at,
        taxonomy_version=getattr(taxonomy, "version", None),
    )


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


if __name__ == "__main__":
    raise SystemExit(main())
