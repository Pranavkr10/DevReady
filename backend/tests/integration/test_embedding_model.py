"""The real MiniLM ONNX model (opt-in: ``pytest -m model``).

Skipped unless DEVREADY_TEST_MODEL_DIR points at a directory with the pinned
files (app/services/embeddings/model_manifest.json), e.g. a Hugging Face cache
snapshot of revision 1110a243fdf4. Nothing is downloaded.

Covers plan 2.2-2.3 (real loader, Hugging Face hub never used), parity with
the 5.4.3a PyTorch reference, determinism, the 4.2 split invariants with the
real tokenizer, and the real-model termination tests 8-12 of section 9.7.
"""

from __future__ import annotations

import asyncio
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from app.services.embedding_text import CONTENT_TOKENS, window_text
from app.services.embeddings.base import RunControl
from app.services.embeddings.errors import (
    EmbeddingInferenceError,
    EmbeddingTimeout,
    InferenceTerminated,
)
from app.services.embeddings.loader import load_onnx_embedder
from app.services.embeddings.service import EmbeddingService, embed_blocking

MODEL_DIR = os.environ.get("DEVREADY_TEST_MODEL_DIR", "").strip()
BACKEND_DIR = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(not MODEL_DIR, reason="DEVREADY_TEST_MODEL_DIR is not set"),
]

TEXTS = [
    "Senior Python engineer: FastAPI, PostgreSQL and Docker on AWS.",
    "React and TypeScript frontend developer for a design system.",
    "Data engineer building Spark and Airflow pipelines.",
    "Kubernetes platform team, Terraform, observability.",
]


@pytest.fixture(scope="module")
def embedder():
    return load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=16)


def _window_texts(embedder, count: int) -> list[str]:
    rng = random.Random(7)
    words = "python fastapi docker kubernetes react sql data team build ship".split()
    out = []
    for _ in range(count):
        text = " ".join(rng.choice(words) for _ in range(CONTENT_TOKENS + 20))
        out.append(embedder.split_tokens(text, CONTENT_TOKENS)[0])
    return out


# --- loading (2.2, 2.3) ---------------------------------------------------------------------


def test_real_loader_passes_every_check(embedder) -> None:
    assert (embedder.dim, embedder.max_seq_length) == (384, 256)
    assert embedder.count_tokens(" ".join(["token"] * 310)) == 310  # no leftover truncation


def _run_python(code: str) -> str:
    out = subprocess.run(
        [sys.executable, "-c", code, MODEL_DIR],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    )
    return out.stdout.strip()


def test_loads_with_huggingface_hub_unimportable() -> None:
    code = (
        "import sys; sys.modules['huggingface_hub'] = None\n"
        "from pathlib import Path\n"
        "from app.services.embeddings.loader import load_onnx_embedder\n"
        "e = load_onnx_embedder(Path(sys.argv[1]), threads=1, batch_size=16)\n"
        "print(e.embed(['hello world']).shape)"
    )
    assert _run_python(code) == "(1, 384)"


def test_huggingface_hub_is_never_imported() -> None:
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from app.services.embeddings.loader import load_onnx_embedder\n"
        "e = load_onnx_embedder(Path(sys.argv[1]), threads=1, batch_size=16)\n"
        "e.embed(['hello world'])\n"
        "print('huggingface_hub' in sys.modules)"
    )
    assert _run_python(code) == "False"


# --- vectors -----------------------------------------------------------------------------------------


def test_parity_with_the_pytorch_reference(embedder) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("sentence_transformers")
    from evaluation.backends.torch_st import TorchSentenceTransformerEmbedder

    reference = TorchSentenceTransformerEmbedder(Path(MODEL_DIR), threads=2)
    texts = TEXTS + _window_texts(embedder, 12)
    cosines = np.sum(embedder.embed(texts) * reference.embed(texts, batch_size=16), axis=1)
    assert cosines.mean() >= 0.9999
    assert cosines.min() >= 0.999


def test_repeated_runs_give_identical_vectors(embedder) -> None:
    np.testing.assert_array_equal(embedder.embed(TEXTS), embedder.embed(TEXTS))


def test_batch_16_and_32_agree() -> None:
    texts = TEXTS * 10
    b16 = load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=16).embed(texts)
    b32 = load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=32).embed(texts)
    assert np.sum(b16 * b32, axis=1).min() >= 0.99999


# --- 4.2 with the real tokenizer ---------------------------------------------------------------------


def _assert_real_split_invariants(embedder, text: str, pieces: list[str], limit: int) -> None:
    position = 0
    for piece in pieces:
        assert piece and piece == piece.strip()
        assert embedder.count_tokens(piece) <= limit
        found = text.find(piece, position)
        assert found >= position
        assert embedder.count_tokens(text[position:found]) == 0  # nothing tokenizable skipped
        position = found + len(piece)
    assert embedder.count_tokens(text[position:]) == 0
    assert pieces == embedder.split_tokens(text, limit)


def _adversarial_texts() -> list[str]:
    rng = random.Random(4242)
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/=._-:?&#"
    base64 = "".join(rng.choice(alphabet[:64]) for _ in range(3000))
    url = "https://example.test/" + "/".join("seg" + str(i) * 7 for i in range(150))
    cjk = "我们正在寻找一名后端工程师负责构建高性能服务" * 30
    emoji = " ".join(["deploy 🚀 ship ✅ café naïve résumé"] * 60)
    mixed = "line one\r\nline\ttwo   three four​five\n" * 80
    one_sentence = " ".join(f"token{i}" for i in range(2000))
    randoms = []
    pool = [base64[:80], "漢字", "😀", "é", "x" * 200, "C++", "node.js", "\u0007bell"]
    for _ in range(200):
        randoms.append(" ".join(rng.choice(pool + ["word"]) for _ in range(rng.randint(1, 120))))
    return [base64, url, cjk, emoji, mixed, one_sentence, *randoms]


def test_split_invariants_with_the_real_tokenizer(embedder) -> None:
    for text in _adversarial_texts():
        for limit in (CONTENT_TOKENS, 17):
            pieces = embedder.split_tokens(text, limit)
            _assert_real_split_invariants(embedder, text, pieces, limit)


def test_windows_never_exceed_126_content_tokens(embedder) -> None:
    for text in _adversarial_texts()[:6]:
        result = window_text(text, embedder)
        assert all(embedder.count_tokens(w) <= CONTENT_TOKENS for w in result.windows)


# --- termination (9.7, tests 8-12) ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def big_batch():
    """One ``session.run`` over 256 full windows, so only ONNX termination can stop it early."""
    embedder = load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=256)
    windows = _window_texts(embedder, 256)
    start = time.perf_counter()
    embedder.embed(windows)
    uninterrupted = time.perf_counter() - start
    return embedder, windows, uninterrupted


def test_8_a_running_onnx_operation_stops_on_the_watchdog(big_batch, capsys) -> None:
    embedder, windows, uninterrupted = big_batch
    assert uninterrupted > 1.0, "the batch is too fast to show termination"

    control = RunControl(run_options=embedder.make_run_options())
    timer = threading.Timer(0.2, control.request_stop, args=("timeout",))
    start = time.perf_counter()
    timer.start()
    with pytest.raises(InferenceTerminated) as info:
        embed_blocking(embedder, windows, control)
    elapsed = time.perf_counter() - start
    cause = info.value.__cause__
    with capsys.disabled():
        print(
            f"\n[terminate] uninterrupted {uninterrupted:.2f}s, stopped after {elapsed:.2f}s; "
            f"ONNX raised {type(cause).__module__}.{type(cause).__name__}: {cause}"
        )
    assert elapsed < 0.5 * uninterrupted
    assert control.thread_returned is True

    service = EmbeddingService(lambda: embedder, inference_timeout_seconds=0.2)
    start = time.perf_counter()
    with pytest.raises(EmbeddingTimeout):
        asyncio.run(service.embed(windows))
    assert time.perf_counter() - start < 0.5 * uninterrupted


def _timed_service(embedder, **kwargs):
    service = EmbeddingService(lambda: embedder, **kwargs)
    releases: list[float] = []
    original = service._semaphore.release

    def release() -> None:
        releases.append(time.monotonic())
        original()

    service._semaphore.release = release  # type: ignore[method-assign]
    return service, releases


def test_9_and_10_caller_cancellation_stops_a_real_operation(big_batch) -> None:
    embedder, windows, uninterrupted = big_batch
    service, releases = _timed_service(embedder, inference_timeout_seconds=0)

    async def scenario() -> float:
        task = asyncio.create_task(service.embed(windows))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic()

    start = time.monotonic()
    raised_at = asyncio.run(scenario())
    control = service.last_control
    assert (control.stop_reason, control.caller_cancelled) == ("cancelled", True)
    assert control.thread_returned is True
    assert raised_at - start < 0.5 * uninterrupted
    # Test 10: the permit was released only after the worker thread had returned.
    assert releases and releases[0] >= control.thread_returned_at
    assert raised_at >= releases[0]


def test_10_semaphore_held_through_a_real_timeout_stop(big_batch) -> None:
    embedder, windows, _ = big_batch
    service, releases = _timed_service(embedder, inference_timeout_seconds=0.2)

    async def scenario() -> None:
        first = asyncio.create_task(service.embed(windows))
        await asyncio.sleep(0.05)
        first_control = service.last_control  # before the second call replaces it
        second = asyncio.create_task(service.embed(TEXTS))
        with pytest.raises(EmbeddingTimeout):
            await first
        assert first_control.thread_returned is True
        assert (await second).shape == (len(TEXTS), 384)
        return first_control, service.last_control

    first_control, second_control = asyncio.run(scenario())
    assert len(releases) == 2
    # The first permit was released only after its worker had returned, and the
    # second inference ran entirely after that release.
    assert releases[0] >= first_control.thread_returned_at
    assert second_control.thread_returned_at >= releases[0]
    assert releases[1] >= second_control.thread_returned_at


def test_11_the_next_inference_runs_normally(big_batch) -> None:
    embedder, windows, _ = big_batch
    service = EmbeddingService(lambda: embedder, inference_timeout_seconds=0.2)
    with pytest.raises(EmbeddingTimeout):
        asyncio.run(service.embed(windows))
    after = asyncio.run(service.embed(TEXTS))
    fresh = load_onnx_embedder(Path(MODEL_DIR), threads=2, batch_size=16).embed(TEXTS)
    assert np.sum(after * fresh, axis=1).min() >= 0.99999


def test_12_a_real_ordinary_error_is_not_a_timeout(embedder, monkeypatch) -> None:
    session = embedder._session

    class WrongDtype:
        def get_inputs(self):
            return session.get_inputs()

        def run(self, names, feeds, run_options=None):
            bad = {k: v.astype(np.float32) for k, v in feeds.items()}
            return session.run(names, bad, run_options)

    monkeypatch.setattr(embedder, "_session", WrongDtype())
    service = EmbeddingService(lambda: embedder, inference_timeout_seconds=5.0)
    with pytest.raises(EmbeddingInferenceError) as info:
        asyncio.run(service.embed(TEXTS))
    assert not isinstance(info.value, EmbeddingTimeout)
    assert service.last_control.stop_reason is None
