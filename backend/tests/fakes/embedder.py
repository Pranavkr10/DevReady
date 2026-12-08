"""A deterministic stand-in for ``TextEmbedder``: no model files, no network.

Tokenizer: whitespace-separated words are words; a word longer than
``piece_chars`` characters is cut into continuation pieces of that size, all
sharing the word's id, like WordPiece ``##`` pieces. So cuts inside a word and
the back-off path of ``split_by_tokens`` can be exercised.

Vectors: SHA-256 of the text, L2-normalized, ``dim`` floats.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

import numpy as np

from app.services.embedding_text import TokenSpans, split_by_tokens
from app.services.embeddings.base import RunControl

_WORD_RE = re.compile(r"\S+")


class FakeEmbedder:
    model_id = "fake/embedder"
    revision = "0" * 40
    backend = "fake"
    max_seq_length = 256

    def __init__(self, *, dim: int = 8, piece_chars: int = 6) -> None:
        if piece_chars < 1:
            raise ValueError("piece_chars must be >= 1")
        self.dim = dim
        self.piece_chars = piece_chars
        self.embed_calls: list[list[str]] = []

    def encode(self, text: str) -> TokenSpans:
        offsets: list[tuple[int, int]] = []
        word_ids: list[int | None] = []
        for word_index, match in enumerate(_WORD_RE.finditer(text)):
            for start in range(match.start(), match.end(), self.piece_chars):
                offsets.append((start, min(start + self.piece_chars, match.end())))
                word_ids.append(word_index)
        return TokenSpans(offsets=offsets, word_ids=word_ids)

    def count_tokens(self, text: str) -> int:
        return len(self.encode(text).offsets)

    def split_tokens(self, text: str, max_tokens: int) -> list[str]:
        return split_by_tokens(text, max_tokens, self.encode)

    def embed(self, texts: Sequence[str], *, control: RunControl | None = None) -> np.ndarray:
        self.embed_calls.append(list(texts))
        rows = []
        for text in texts:
            digest = b""
            counter = 0
            while len(digest) < self.dim * 4:
                digest += hashlib.sha256(f"{counter}:{text}".encode()).digest()
                counter += 1
            raw = np.frombuffer(digest[: self.dim * 4], dtype=np.uint32).astype(np.float64)
            rows.append(raw - 2**31)
        if not rows:
            return np.zeros((0, self.dim), dtype=np.float32)
        matrix = np.vstack(rows)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return (matrix / np.maximum(norms, 1e-12)).astype(np.float32)
