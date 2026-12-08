"""embedding_version, input_hash, RunControl flags and import cost (plan 1, 6, 9.2)."""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.embeddings.base import RunControl
from app.services.embeddings.version import (
    EMBEDDING_VERSION,
    VERSION_MAX_LENGTH,
    build_embedding_version,
    input_hash,
)
from tests.fakes.embedder import FakeEmbedder

APPROVED_VERSION = (
    "minilm-l6-v2@1110a243fdf4/onnx-fp32/pool-mean-l2/w128-o0-sent-max16/agg-mean-l2/prep1"
)


def test_version_is_the_approved_string() -> None:
    assert EMBEDDING_VERSION == APPROVED_VERSION
    assert len(EMBEDDING_VERSION) == 85 <= VERSION_MAX_LENGTH


@pytest.mark.parametrize(
    "change",
    [
        {"model_slug": "other-model"},
        {"revision": "f" * 40},
        {"backend": "onnx-int8"},
        {"pooling": "pool-cls"},
        {"window_tokens": 256},
        {"overlap_tokens": 32},
        {"packing": "fixed"},
        {"max_windows": 8},
        {"aggregation": "agg-max"},
        {"template": "prep2"},
    ],
)
def test_every_component_changes_the_version(change: dict) -> None:
    assert build_embedding_version(**change) != EMBEDDING_VERSION


def test_a_version_over_128_characters_is_rejected() -> None:
    with pytest.raises(ValueError):
        build_embedding_version(model_slug="m" * 120)


def test_input_hash_is_sha256_of_version_nul_text() -> None:
    text = "Backend Engineer\nSkills: python\nBuild APIs."
    expected = hashlib.sha256(f"{EMBEDDING_VERSION}\x00{text}".encode()).hexdigest()
    assert input_hash(text) == expected
    assert len(input_hash(text)) == 64
    assert input_hash(text) == input_hash(text)
    assert input_hash(text + " ") != input_hash(text)
    assert input_hash(text, version="other") != input_hash(text)


# --- RunControl (plan 9.2) ------------------------------------------------------------


class _Options:
    terminate = False


def test_request_stop_keeps_the_first_reason_and_sets_terminate() -> None:
    control = RunControl(run_options=_Options())
    control.request_stop("timeout")
    control.request_stop("cancelled")
    assert control.stop_reason == "timeout"
    assert control.run_options.terminate is True
    assert control.caller_cancelled is False


def test_cancellation_after_a_timeout_is_recorded_separately() -> None:
    control = RunControl(run_options=_Options())
    control.request_stop("timeout")
    first, second = asyncio.CancelledError("first"), asyncio.CancelledError("second")
    control.note_cancelled(first)
    control.note_cancelled(second)
    assert control.stop_reason == "timeout"  # first reason, never overwritten
    assert control.caller_cancelled is True
    assert control.first_cancel is first


def test_cancellation_first_sets_the_reason() -> None:
    control = RunControl()  # the fake embedder has no RunOptions
    control.note_cancelled(asyncio.CancelledError())
    assert (control.stop_reason, control.caller_cancelled) == ("cancelled", True)


# --- interface and import cost -----------------------------------------------------------


def test_fake_embedder_returns_unit_float32_vectors() -> None:
    fake = FakeEmbedder(dim=16)
    vectors = fake.embed(["a", "b", "a"])
    assert vectors.shape == (3, 16) and vectors.dtype.name == "float32"
    assert abs(float((vectors**2).sum(axis=1).max()) - 1.0) < 1e-5
    assert (vectors[0] == vectors[2]).all() and not (vectors[0] == vectors[1]).all()
    assert fake.embed([]).shape == (0, 16)


def test_embedding_modules_import_no_model_libraries() -> None:
    code = (
        "import sys, app.services.embedding_text, app.services.embeddings.base, "
        "app.services.embeddings.version, app.services.embeddings.errors, app.main; "
        "print(sorted(m for m in ('onnxruntime', 'tokenizers', 'torch', "
        "'sentence_transformers', 'huggingface_hub') if m in sys.modules))"
    )
    backend = Path(__file__).resolve().parents[2]
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=backend, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"
