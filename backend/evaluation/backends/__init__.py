"""Embedding backends for the offline benchmark (step 5.4.3a).

Nothing here is imported by ``app``. Each backend embeds text windows into
L2-normalized float32 vectors, the contract of the plan's ``TextEmbedder``:

- ``onnx``: ONNX Runtime on ``onnx/model.onnx`` (fp32) with the Hugging Face
  ``tokenizers`` tokenizer, mean pooling and L2 normalization. This is the
  candidate for production (step 5.4.3b moves it into ``app``).
- ``torch``: sentence-transformers on PyTorch CPU, the reference.
- ``fake``: deterministic hash-based vectors, for tests; no model files.

``load_backend`` imports heavy libraries lazily, so loading this package costs
nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import numpy as np


class BenchEmbedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str], *, batch_size: int) -> np.ndarray:
        """(n, dim) float32, each row L2-normalized."""
        ...


BACKENDS: tuple[str, ...] = ("onnx", "torch", "fake")


def load_backend(name: str, model_dir: Path | None, *, threads: int) -> BenchEmbedder:
    if name == "fake":
        from evaluation.backends.fake import FakeBenchEmbedder

        return FakeBenchEmbedder()
    if model_dir is None:
        raise ValueError(f"backend {name!r} needs --model-dir")
    if name == "onnx":
        from evaluation.backends.onnx_fp32 import OnnxFp32Embedder

        return OnnxFp32Embedder(model_dir, threads=threads)
    if name == "torch":
        from evaluation.backends.torch_st import TorchSentenceTransformerEmbedder

        return TorchSentenceTransformerEmbedder(model_dir, threads=threads)
    raise ValueError(f"unknown backend {name!r}; known: {BACKENDS}")


def l2_normalize(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return (matrix / np.maximum(norms, 1e-12)).astype(np.float32)
