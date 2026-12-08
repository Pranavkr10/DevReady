"""The process-wide embedder singleton (plan section 1).

Loaded lazily on first use (or at startup with ``EMBEDDING_WARMUP``), under a
``threading.Lock`` so concurrent first calls load the model once. A failed load
is cached for ``FAILURE_RETRY_SECONDS`` and then retried, so a broken model
directory is not reloaded on every request.

Nothing here imports ONNX Runtime or the tokenizer at module import time.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

from app.core.config import Settings, settings
from app.services.embeddings.base import TextEmbedder
from app.services.embeddings.errors import EmbeddingUnavailable

FAILURE_RETRY_SECONDS = 60.0

Loader = Callable[[Settings], TextEmbedder]
Clock = Callable[[], float]


def _load_from_settings(cfg: Settings) -> TextEmbedder:
    from app.services.embeddings.loader import load_onnx_embedder

    return load_onnx_embedder(
        Path(cfg.EMBEDDING_MODEL_DIR),
        threads=cfg.EMBEDDING_INTRA_OP_THREADS,
        batch_size=cfg.EMBEDDING_BATCH_SIZE,
    )


class EmbedderProvider:
    """Thread-safe lazy singleton with a cached, time-limited load failure."""

    def __init__(
        self,
        cfg: Settings = settings,
        *,
        loader: Loader = _load_from_settings,
        clock: Clock = time.monotonic,
        retry_seconds: float = FAILURE_RETRY_SECONDS,
    ) -> None:
        self._cfg = cfg
        self._loader = loader
        self._clock = clock
        self._retry_seconds = retry_seconds
        self._lock = threading.Lock()
        self._embedder: TextEmbedder | None = None
        self._failure: EmbeddingUnavailable | None = None
        self._failed_at = 0.0

    def __call__(self) -> TextEmbedder:
        embedder = self._embedder
        if embedder is not None:
            return embedder
        with self._lock:
            if self._embedder is not None:
                return self._embedder
            if self._failure is not None and self._clock() - self._failed_at < self._retry_seconds:
                # A fresh exception per call: re-raising one shared object would grow
                # its traceback on every call and share it between threads.
                raise EmbeddingUnavailable(str(self._failure)) from None
            try:
                self._embedder = self._loader(self._cfg)
            except EmbeddingUnavailable as exc:
                self._failure, self._failed_at = exc, self._clock()
                raise
            except Exception as exc:
                failure = EmbeddingUnavailable(
                    f"embedding model unusable (load): {type(exc).__name__}"
                )
                self._failure, self._failed_at = failure, self._clock()
                raise failure from exc
            self._failure = None
            return self._embedder


_provider = EmbedderProvider()


def get_text_embedder() -> TextEmbedder:
    """The process-wide embedder. Raises ``EmbeddingUnavailable`` if it cannot be loaded."""
    return _provider()
