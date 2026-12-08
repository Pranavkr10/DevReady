"""Deterministic stand-in embedder for tests: no model, no network."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

import numpy as np

from evaluation.backends import l2_normalize


class FakeBenchEmbedder:
    name = "fake"
    dim = 8

    def embed(self, texts: Sequence[str], *, batch_size: int) -> np.ndarray:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        rows = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            rows.append(np.frombuffer(digest[: self.dim * 4], dtype=np.uint32).astype(np.float64))
        if not rows:
            return np.zeros((0, self.dim), dtype=np.float32)
        return l2_normalize(np.vstack(rows) - 2**31)
