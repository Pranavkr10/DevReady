"""``embedding_version`` and ``input_hash`` (plan section 6).

The version names every stage that changes a stored vector, so vectors made
differently are never mixed: model and revision / backend and precision /
token pooling / windowing / window aggregation / input template.
"""

from __future__ import annotations

import hashlib

from app.services.embedding_text import INPUT_TEMPLATE_VERSION, MAX_WINDOWS, WINDOW_TOKENS

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_SLUG = "minilm-l6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
BACKEND = "onnx-fp32"
POOLING = "pool-mean-l2"
WINDOW_OVERLAP_TOKENS = 0
PACKING = "sent"
AGGREGATION = "agg-mean-l2"
VERSION_MAX_LENGTH = 128  # job_embeddings.embedding_version is VARCHAR(128)


def build_embedding_version(
    *,
    model_slug: str = MODEL_SLUG,
    revision: str = MODEL_REVISION,
    backend: str = BACKEND,
    pooling: str = POOLING,
    window_tokens: int = WINDOW_TOKENS,
    overlap_tokens: int = WINDOW_OVERLAP_TOKENS,
    packing: str = PACKING,
    max_windows: int = MAX_WINDOWS,
    aggregation: str = AGGREGATION,
    template: str = INPUT_TEMPLATE_VERSION,
) -> str:
    version = (
        f"{model_slug}@{revision[:12]}/{backend}/{pooling}/"
        f"w{window_tokens}-o{overlap_tokens}-{packing}-max{max_windows}/{aggregation}/{template}"
    )
    if len(version) > VERSION_MAX_LENGTH:
        raise ValueError(f"embedding_version longer than {VERSION_MAX_LENGTH} characters")
    return version


EMBEDDING_VERSION = build_embedding_version()


def input_hash(text: str, *, version: str = EMBEDDING_VERSION) -> str:
    """SHA-256 hex of ``version + "\\x00" + text``: unchanged input is never re-embedded."""
    return hashlib.sha256(f"{version}\x00{text}".encode()).hexdigest()
