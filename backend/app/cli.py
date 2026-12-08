"""Command-line entry points: ``python -m app.cli sync`` and ``embed-jobs``.

``sync`` runs one full job sync, the scheduled path for ingestion (cron every
6 hours). It prints the result as JSON on stdout. With ``--embed`` (off by
default) it then embeds new or changed jobs **inside the same lock hold** and
prints ``{"sync": ..., "embed": ...}``.

``embed-jobs`` embeds new or changed eligible jobs into ``job_embeddings``
under the same shared lock as ``sync`` (``DRSY``/1). It prints the result as
JSON on stdout. Runs are resumable: jobs not embedded (cap, failure, lost
lock) are selected again by the next run.

Exit codes (for ``sync --embed``, the more severe of the two steps:
70 > 78 > 1 > 0):

- 0: the run finished (``sync``: ``feed_end_reached`` or ``cap_reached``;
  ``embed-jobs``: ``completed``, possibly with ``more_pending``);
- 1: the run stopped early or partly failed (``rate_limited``,
  ``partial_failure``, a lost lock); what was already written is kept;
- 70 (EX_SOFTWARE): unexpected error before or around the run, e.g. the
  database cannot be reached; the traceback goes to stderr;
- 75 (EX_TEMPFAIL): skipped, another sync holds the lock;
- 78 (EX_CONFIG): configuration error, e.g. a pooled URL for the lock or an
  unusable embedding model.

Every run also logs one JSON summary line per step on stderr
(``app.sync.summary``: ``job_sync_summary`` / ``job_embed_summary``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from app.core.app_logging import configure_logging
from app.core.config import Settings, settings
from app.core.exceptions import ConfigurationError
from app.services.job_embedder import (
    EmbedJobsResult,
    embed_jobs_step,
    emit_embed_summary,
    run_embed_jobs,
)
from app.services.job_sync import emit_sync_summary, run_job_sync
from app.services.sync_lock import LockHandle, SyncAlreadyRunning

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
    sync.add_argument(
        "--embed",
        action="store_true",
        help="After the sync, embed new or changed jobs under the same lock (off by default).",
    )
    embed = commands.add_parser(
        "embed-jobs", help="Embed new or changed eligible jobs and print the result as JSON."
    )
    embed.add_argument(
        "--max-jobs",
        type=_positive_int,
        default=cfg.EMBEDDING_MAX_JOBS_PER_RUN,
        help=f"Jobs per run (default EMBEDDING_MAX_JOBS_PER_RUN = {cfg.EMBEDDING_MAX_JOBS_PER_RUN}).",
    )
    return parser


def _default_provider() -> Any:
    from app.services.embeddings.factory import get_text_embedder

    return get_text_embedder


def _embed_exit(result: EmbedJobsResult) -> int:
    return EXIT_INCOMPLETE if result.partial_failure else EXIT_OK


def _most_severe(*codes: int) -> int:
    order = {EXIT_CRASH: 4, EXIT_CONFIG: 3, EXIT_INCOMPLETE: 2, EXIT_OK: 1}
    return max(codes, key=lambda code: order.get(code, 0))


async def sync_command(args: argparse.Namespace, cfg: Settings, **overrides: Any) -> int:
    """Run the ``sync`` command; ``overrides`` go to ``run_job_sync`` (tests).

    ``run_job_sync`` logs the summary once it starts; a failure while setting
    up (session factory, taxonomy) logs one here instead. ``embedder_provider``
    in ``overrides`` replaces the model loader for ``--embed`` (tests).
    """
    started_at = time.monotonic()
    run_started = False
    embed_requested = bool(getattr(args, "embed", False))
    provider = overrides.pop("embedder_provider", None)
    embed_state: dict[str, Any] = {}
    try:
        if "session_factory" not in overrides:
            from app.core.database import get_session_factory

            overrides["session_factory"] = get_session_factory()
        if "taxonomy" not in overrides:
            from app.api.deps import get_skill_taxonomy

            overrides["taxonomy"] = get_skill_taxonomy()

        if embed_requested:
            overrides["after_sync"] = _embed_after_sync(
                cfg,
                session_factory=overrides["session_factory"],
                taxonomy_version=overrides["taxonomy"].version,
                provider=provider or _default_provider(),
                state=embed_state,
            )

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

    sync_body = to_sync_response(result).model_dump()
    sync_code = (
        EXIT_INCOMPLETE if result.outcome in ("rate_limited", "partial_failure") else EXIT_OK
    )
    if not embed_requested:
        print(json.dumps(sync_body, indent=2))
        return sync_code
    embed_result: EmbedJobsResult | None = embed_state.get("result")
    embed_body = asdict(embed_result) if embed_result else {"error": embed_state.get("error")}
    print(json.dumps({"sync": sync_body, "embed": embed_body}, indent=2, default=str))
    embed_code = _embed_exit(embed_result) if embed_result else embed_state.get("exit", EXIT_CRASH)
    return _most_severe(sync_code, embed_code)


def _embed_after_sync(
    cfg: Settings,
    *,
    session_factory: Any,
    taxonomy_version: str,
    provider: Any,
    state: dict[str, Any],
) -> Any:
    """The ``--embed`` step: runs inside the sync's lock hold and never raises
    (except cancellation), so an embedding problem cannot hide the sync result."""

    async def after(handle: LockHandle | None, _sync_result: Any) -> None:
        try:
            state["result"] = await embed_jobs_step(
                cfg=cfg,
                session_factory=session_factory,
                taxonomy_version=taxonomy_version,
                provider=provider,
                handle=handle,
                trigger="sync",
                max_jobs=cfg.EMBEDDING_MAX_JOBS_PER_RUN,
            )
        except ConfigurationError as exc:
            print(f"embedding configuration error: {exc}", file=sys.stderr)
            state.update(exit=EXIT_CONFIG, error=type(exc).__name__)
        except Exception as exc:
            logger.exception("Job embedding crashed")
            print(f"embedding error: {type(exc).__name__}", file=sys.stderr)
            state.update(exit=EXIT_CRASH, error=type(exc).__name__)

    return after


async def embed_jobs_command(args: argparse.Namespace, cfg: Settings, **overrides: Any) -> int:
    """Run ``embed-jobs``. ``overrides``: ``session_factory``, ``taxonomy``,
    ``embedder_provider`` and ``lock`` (tests)."""
    started_at = time.monotonic()
    run_started = False
    try:
        session_factory = overrides.get("session_factory")
        if session_factory is None:
            from app.core.database import get_session_factory

            session_factory = get_session_factory()
        taxonomy = overrides.get("taxonomy")
        if taxonomy is None:
            from app.api.deps import get_skill_taxonomy

            taxonomy = get_skill_taxonomy()
        provider = overrides.get("embedder_provider") or _default_provider()
        extra = {"lock": overrides["lock"]} if "lock" in overrides else {}

        run_started = True
        result = await run_embed_jobs(
            cfg=cfg,
            session_factory=session_factory,
            taxonomy_version=taxonomy.version,
            provider=provider,
            max_jobs=args.max_jobs,
            **extra,
        )
    except SyncAlreadyRunning:
        print("skipped: sync in progress")
        return EXIT_LOCKED
    except ConfigurationError as exc:
        if not run_started:
            _embed_setup_failure_summary("config_error", started_at)
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except Exception as exc:
        if not run_started:
            _embed_setup_failure_summary("error", started_at)
        logger.exception("Job embedding crashed")
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return EXIT_CRASH

    print(json.dumps(asdict(result), indent=2, default=str))
    return _embed_exit(result)


def main(argv: Sequence[str] | None = None, cfg: Settings = settings) -> int:
    args = build_parser(cfg).parse_args(argv)
    configure_logging()
    if args.command == "sync":
        return asyncio.run(sync_command(args, cfg))
    if args.command == "embed-jobs":
        return asyncio.run(embed_jobs_command(args, cfg))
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


def _embed_setup_failure_summary(final_outcome: str, started_at: float) -> None:
    emit_embed_summary(
        trigger="cli",
        result=None,
        final_outcome=final_outcome,
        duration_seconds=time.monotonic() - started_at,
        embedding_version=None,
    )


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


if __name__ == "__main__":
    raise SystemExit(main())
