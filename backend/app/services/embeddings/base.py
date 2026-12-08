"""The embedder interface and the per-call stop control (plan sections 1 and 9.2)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import numpy as np

StopReason = Literal["timeout", "cancelled"]


@dataclass(eq=False)
class RunControl:
    """Stop state for one embedding call.

    ``stop_reason`` is the first reason ONNX was asked to terminate and is never
    overwritten. ``caller_cancelled`` records every cancellation the caller side
    sees, including one that arrives after a timeout already requested the stop.
    The outcome is decided from both, after the worker has returned.

    ``run_options`` is the ``onnxruntime.RunOptions`` of this call (None for the
    fake embedder); setting its ``terminate`` flag stops a running ``session.run``.
    """

    run_options: Any = None
    stop_reason: StopReason | None = None
    caller_cancelled: bool = False
    first_cancel: asyncio.CancelledError | None = None
    thread_returned: bool = False
    thread_returned_at: float | None = None
    """``time.monotonic()`` when the worker thread returned (tests check ordering)."""

    @property
    def stop_requested(self) -> bool:
        return self.stop_reason is not None

    def request_stop(self, reason: StopReason) -> None:
        """Record the reason (first one wins), then ask ONNX Runtime to terminate."""
        if self.stop_reason is None:
            self.stop_reason = reason
        if self.run_options is not None:
            self.run_options.terminate = True

    def note_cancelled(self, exc: asyncio.CancelledError) -> None:
        """Record a caller cancellation and request a stop (keeps an earlier reason)."""
        self.caller_cancelled = True
        if self.first_cancel is None:
            self.first_cancel = exc
        self.request_stop("cancelled")


class TextEmbedder(Protocol):
    """Embeds text windows into L2-normalized float32 vectors.

    ``count_tokens`` counts content wordpieces (no special tokens, no
    truncation). ``split_tokens`` cuts a text into pieces of at most
    ``max_tokens`` tokens each (plan section 4.2). ``embed`` is synchronous and
    CPU-bound; it never runs on the event loop.
    """

    model_id: str
    revision: str
    backend: str
    dim: int
    max_seq_length: int

    def count_tokens(self, text: str) -> int: ...

    def split_tokens(self, text: str, max_tokens: int) -> list[str]: ...

    def embed(self, texts: Sequence[str], *, control: RunControl | None = None) -> np.ndarray: ...
