"""MiniLM on ONNX Runtime fp32, reproducing the sentence-transformers pipeline.

``modules.json`` is Transformer -> Pooling(mean) -> Normalize, so each window
is tokenized with ``[CLS]``/``[SEP]``, run through ``onnx/model.onnx``,
mean-pooled with the attention mask (padding never counts) and L2-normalized.

Instances are built and verified by ``app.services.embeddings.loader``. Two
tokenizers from the same ``tokenizer.json`` are used, both configured
explicitly (the file has truncation and padding at 128 built in):

- the counting tokenizer: no truncation, no padding, no special tokens;
- the inference tokenizer: truncation at ``max_seq_length`` (a guard; windows
  are at most 128 tokens) and padding to the longest text in the batch.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from app.services.embedding_text import TokenSpans, split_by_tokens
from app.services.embeddings.base import RunControl
from app.services.embeddings.errors import InferenceTerminated


class OnnxMiniLMEmbedder:
    backend = "onnx-fp32"

    def __init__(
        self,
        *,
        session: Any,
        counting_tokenizer: Any,
        inference_tokenizer: Any,
        model_id: str,
        revision: str,
        dim: int,
        max_seq_length: int,
        batch_size: int,
        intra_op_threads: int,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        self._session = session
        self._counting = counting_tokenizer
        self._inference = inference_tokenizer
        self._input_names = {i.name for i in session.get_inputs()}
        self.model_id = model_id
        self.revision = revision
        self.dim = dim
        self.max_seq_length = max_seq_length
        self.batch_size = batch_size
        self.intra_op_threads = intra_op_threads

    # --- tokens ---------------------------------------------------------------------

    def encode(self, text: str) -> TokenSpans:
        encoding = self._counting.encode(text, add_special_tokens=False)
        return TokenSpans(offsets=list(encoding.offsets), word_ids=list(encoding.word_ids))

    def count_tokens(self, text: str) -> int:
        return len(self._counting.encode(text, add_special_tokens=False).ids)

    def split_tokens(self, text: str, max_tokens: int) -> list[str]:
        return split_by_tokens(text, max_tokens, self.encode)

    # --- inference ----------------------------------------------------------------------

    def make_run_options(self) -> Any:
        """A fresh ``onnxruntime.RunOptions`` for one call (``terminate`` starts False)."""
        import onnxruntime as ort

        return ort.RunOptions()

    def embed(self, texts: Sequence[str], *, control: RunControl | None = None) -> np.ndarray:
        """(n, dim) float32, rows L2-normalized; batches of ``batch_size``.

        Before each batch, a requested stop raises ``InferenceTerminated``.
        Errors from ``session.run`` propagate unchanged; ``EmbeddingService``
        classifies them (plan section 9.4).
        """
        run_options = control.run_options if control is not None else None
        out: list[np.ndarray] = []
        for start in range(0, len(texts), self.batch_size):
            if control is not None and control.stop_requested:
                raise InferenceTerminated("stop requested before the next batch")
            out.append(self._embed_batch(list(texts[start : start + self.batch_size]), run_options))
        if not out:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack(out)

    def _embed_batch(self, batch: list[str], run_options: Any) -> np.ndarray:
        encodings = self._inference.encode_batch(batch)
        ids = np.array([e.ids for e in encodings], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)
        token_embeddings = self._session.run(None, feeds, run_options)[0]  # (batch, seq, dim)
        weights = mask[:, :, None].astype(np.float32)
        pooled = (token_embeddings * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        return (pooled / np.maximum(norms, 1e-12)).astype(np.float32)
