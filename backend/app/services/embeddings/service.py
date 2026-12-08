"""Concurrency, timeouts and cancellation around one embedder (plan section 9).

``embed(texts)``:

1. Load the embedder (in a thread) and acquire the semaphore within the queue
   timeout; otherwise ``EmbeddingBusy``. Nothing has run.
2. Start the **worker task**: the inference in a thread
   (``anyio.to_thread.run_sync(..., abandon_on_cancel=False)``). The service
   never cancels it.
3. Wait through a cancellable ``asyncio.wait``. On the inference timeout,
   ``request_stop("timeout")``; on caller cancellation, ``note_cancelled``.
   Both set ``RunOptions.terminate``.
4. Always wait (shielded, in a loop) until the worker has returned, recording
   every further cancellation; only then release the semaphore.
5. Resolve: caller cancelled -> the first ``CancelledError``; worker stopped ->
   ``EmbeddingTimeout``; ordinary error -> ``EmbeddingInferenceError``;
   otherwise the vectors.

Logs carry exception class names only, never text or exception messages.
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from collections.abc import Callable, Sequence
from typing import Any

import anyio
import numpy as np

from app.services.embeddings.base import RunControl, TextEmbedder
from app.services.embeddings.errors import (
    EmbeddingBusy,
    EmbeddingInferenceError,
    EmbeddingTimeout,
    InferenceTerminated,
)

logger = logging.getLogger(__name__)

EmbedderProvider = Callable[[], TextEmbedder]


def _run_options_for(embedder: TextEmbedder) -> Any:
    make = getattr(embedder, "make_run_options", None)
    return make() if callable(make) else None


def _log_failure(message: str, exc: BaseException) -> None:
    """Class name and traceback frames only: the exception's message may quote input."""
    frames = "".join(traceback.format_tb(exc.__traceback__))
    logger.warning(
        "%s: %s\n%s",
        message,
        type(exc).__name__,
        frames,
        extra={"event": "embedding_failed", "error_type": type(exc).__name__},
    )


def embed_blocking(embedder: TextEmbedder, texts: Sequence[str], control: RunControl) -> np.ndarray:
    """The worker thread function: run the embedder and classify its failures.

    An ordinary failure is logged here once (class name and frames, no message)
    and re-raised as ``EmbeddingInferenceError`` **without** the original
    exception attached, so its message can't reach a caller's logs. A failure
    after a stop request becomes the internal ``InferenceTerminated``, which
    keeps its cause (never shown to callers; it becomes ``EmbeddingTimeout``).
    """
    try:
        return embedder.embed(texts, control=control)
    except InferenceTerminated:
        raise
    except Exception as exc:
        if control.stop_requested:
            raise InferenceTerminated("stopped on request") from exc
        _log_failure("Embedding inference failed", exc)
        raise EmbeddingInferenceError(type(exc).__name__) from None
    finally:
        control.thread_returned_at = time.monotonic()
        control.thread_returned = True


class EmbeddingService:
    def __init__(
        self,
        provider: EmbedderProvider,
        *,
        max_concurrency: int = 1,
        queue_timeout_seconds: float = 10.0,
        inference_timeout_seconds: float = 10.0,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if queue_timeout_seconds <= 0:
            raise ValueError("queue_timeout_seconds must be > 0")
        if inference_timeout_seconds < 0:
            raise ValueError("inference_timeout_seconds must be >= 0 (0 = off)")
        self._provider = provider
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._queue_timeout = queue_timeout_seconds
        self._inference_timeout = inference_timeout_seconds or None
        self.last_control: RunControl | None = None
        """The most recent call's control, for tests and diagnostics."""

    async def embed(self, texts: Sequence[str]) -> np.ndarray:
        embedder = await anyio.to_thread.run_sync(self._provider)
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self._queue_timeout)
        except TimeoutError:
            raise EmbeddingBusy("embedding is busy; retry later") from None

        # From here on the permit is ours: every path below releases it, including
        # a failure while preparing the call (no await happens before the try).
        worker: asyncio.Task[np.ndarray] | None = None
        try:
            try:
                control = RunControl(run_options=_run_options_for(embedder))
            except Exception as exc:
                _log_failure("Preparing an embedding call failed", exc)
                raise EmbeddingInferenceError(type(exc).__name__) from None
            self.last_control = control
            worker = asyncio.create_task(
                anyio.to_thread.run_sync(
                    embed_blocking, embedder, list(texts), control, abandon_on_cancel=False
                )
            )
            try:
                done, _ = await asyncio.wait({worker}, timeout=self._inference_timeout)
                if worker not in done:
                    control.request_stop("timeout")
            except asyncio.CancelledError as exc:
                control.note_cancelled(exc)
        finally:
            if worker is not None:
                await self._wait_until_done(worker, control)
            self._semaphore.release()
        return self._resolve(worker, control)

    @staticmethod
    async def _wait_until_done(worker: asyncio.Task[np.ndarray], control: RunControl) -> None:
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError as exc:
                if worker.cancelled():  # the worker itself (event-loop shutdown), not the caller
                    break
                control.note_cancelled(exc)  # recorded even if stop_reason is already "timeout"
            except Exception:
                pass  # the worker's own outcome; read in _resolve

    @staticmethod
    def _resolve(worker: asyncio.Task[np.ndarray], control: RunControl) -> np.ndarray:
        if worker.cancelled():  # only from event-loop shutdown; the service never cancels it
            raise control.first_cancel or asyncio.CancelledError()
        error = worker.exception()
        if control.caller_cancelled:
            if error is not None:
                logger.info(
                    "Embedding result discarded after cancellation: %s",
                    type(error).__name__,
                    extra={"event": "embedding_cancelled"},
                )
            raise control.first_cancel or asyncio.CancelledError()
        if error is None:
            return worker.result()
        if isinstance(error, InferenceTerminated):
            logger.warning(
                "Embedding stopped by the inference timeout",
                extra={"event": "embedding_timeout", "stop_reason": control.stop_reason},
            )
            raise EmbeddingTimeout("embedding took too long and was stopped") from None
        if isinstance(error, EmbeddingInferenceError):
            raise error  # already logged by the worker, carries no cause
        _log_failure("Embedding inference failed", error)
        raise EmbeddingInferenceError(type(error).__name__) from None
