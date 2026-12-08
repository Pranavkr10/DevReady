"""Reference backend: sentence-transformers on PyTorch CPU (benchmark only).

Loads the same Hugging Face snapshot directory as the ONNX backend (it uses
``model.safetensors``), offline, on the CPU, with normalized embeddings.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from evaluation.backends.onnx_fp32 import read_model_limits


class TorchSentenceTransformerEmbedder:
    name = "torch"

    def __init__(self, model_dir: Path, *, threads: int) -> None:
        import torch
        from sentence_transformers import SentenceTransformer

        torch.set_num_threads(threads)
        self.dim, self.max_seq_length = read_model_limits(model_dir)
        self._model = SentenceTransformer(str(model_dir), device="cpu", local_files_only=True)

    def embed(self, texts: Sequence[str], *, batch_size: int) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        vectors = self._model.encode(
            list(texts),
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)
