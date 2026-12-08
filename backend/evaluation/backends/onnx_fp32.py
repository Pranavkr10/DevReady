"""MiniLM on ONNX Runtime (fp32), reproducing the sentence-transformers pipeline.

``modules.json`` of all-MiniLM-L6-v2 is Transformer -> Pooling(mean) ->
Normalize, so: tokenize (truncate to ``max_seq_length``), run
``onnx/model.onnx``, mean-pool the token embeddings with the attention mask,
then L2-normalize.

Model directory layout (a Hugging Face snapshot): ``onnx/model.onnx``,
``tokenizer.json``, ``sentence_bert_config.json``, ``1_Pooling/config.json``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from evaluation.backends import l2_normalize


def read_model_limits(model_dir: Path) -> tuple[int, int]:
    """(dim, max_seq_length) from the model's own config files."""
    pooling = json.loads((model_dir / "1_Pooling" / "config.json").read_text(encoding="utf-8"))
    sbert = json.loads((model_dir / "sentence_bert_config.json").read_text(encoding="utf-8"))
    return int(pooling["word_embedding_dimension"]), int(sbert["max_seq_length"])


class OnnxFp32Embedder:
    name = "onnx"

    def __init__(self, model_dir: Path, *, threads: int) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.dim, self.max_seq_length = read_model_limits(model_dir)
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(model_dir / "onnx" / "model.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = {i.name for i in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=self.max_seq_length)
        self._tokenizer.enable_padding()

    def embed(self, texts: Sequence[str], *, batch_size: int) -> np.ndarray:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        out = []
        for start in range(0, len(texts), batch_size):
            out.append(self._embed_batch(list(texts[start : start + batch_size])))
        if not out:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack(out)

    def _embed_batch(self, batch: list[str]) -> np.ndarray:
        encodings = self._tokenizer.encode_batch(batch)
        ids = np.array([e.ids for e in encodings], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)
        token_embeddings = self._session.run(None, feeds)[0]  # (batch, seq, dim)
        weights = mask[:, :, None].astype(np.float32)
        summed = (token_embeddings * weights).sum(axis=1)
        counts = np.maximum(weights.sum(axis=1), 1e-9)
        return l2_normalize(summed / counts)
