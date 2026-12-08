"""The embedder singleton and the model fetch script (plan sections 1 and 2.3)."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

from app.core.config import Settings
from app.services.embeddings.errors import EmbeddingUnavailable
from app.services.embeddings.factory import EmbedderProvider
from tests.fakes.embedder import FakeEmbedder


def _cfg() -> Settings:
    return Settings.model_construct(**Settings(_env_file=None).model_dump())


def test_concurrent_first_calls_load_once() -> None:
    loads: list[int] = []

    def slow_loader(_cfg: Settings) -> FakeEmbedder:
        loads.append(1)
        time.sleep(0.2)
        return FakeEmbedder()

    provider = EmbedderProvider(_cfg(), loader=slow_loader)
    results: list[object] = []
    threads = [threading.Thread(target=lambda: results.append(provider())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(loads) == 1
    assert len(results) == 8 and all(r is results[0] for r in results)


def test_a_failed_load_is_cached_then_retried() -> None:
    now = [100.0]
    calls: list[int] = []
    succeed = [False]

    def loader(_cfg: Settings) -> FakeEmbedder:
        calls.append(1)
        if not succeed[0]:
            raise EmbeddingUnavailable("embedding model unusable (files): x is missing")
        return FakeEmbedder()

    provider = EmbedderProvider(_cfg(), loader=loader, clock=lambda: now[0], retry_seconds=60)
    for _ in range(3):
        with pytest.raises(EmbeddingUnavailable):
            provider()
    assert len(calls) == 1  # cached failure, no reload on every call

    now[0] += 61
    succeed[0] = True
    assert isinstance(provider(), FakeEmbedder)
    assert len(calls) == 2


def test_an_unexpected_load_error_becomes_unavailable() -> None:
    def loader(_cfg: Settings):
        raise MemoryError("out of memory")

    provider = EmbedderProvider(_cfg(), loader=loader)
    with pytest.raises(EmbeddingUnavailable, match=r"\(load\): MemoryError"):
        provider()


# --- fetch script ---------------------------------------------------------------------------


def test_fetch_copies_the_manifest_files_and_verifies_them(tmp_path: Path, monkeypatch) -> None:
    from scripts import fetch_embedding_model as fetch_script
    from tests.fakes.model_stubs import write_model_dir

    source, manifest = write_model_dir(tmp_path / "hub")
    monkeypatch.setattr(fetch_script, "load_manifest", lambda: manifest)
    requested: list[tuple[str, str, str]] = []

    def download(repo_id: str, filename: str, revision: str) -> str:
        requested.append((repo_id, filename, revision))
        return str(source.joinpath(*filename.split("/")))

    dest = tmp_path / "models" / "m"
    fetch_script.fetch(dest, download=download)
    assert {f for _, f, _ in requested} == set(manifest["files"])
    assert all(repo == "stub/model" and rev == "0" * 40 for repo, _, rev in requested)

    # A corrupted download fails verification.
    shutil.rmtree(dest)
    (source / "config.json").write_bytes(b"[]")
    with pytest.raises(EmbeddingUnavailable):
        fetch_script.fetch(dest, download=download)


def test_cached_failures_are_fresh_exceptions_with_bounded_tracebacks() -> None:
    def loader(_cfg: Settings):
        raise EmbeddingUnavailable("embedding model unusable (files): x is missing")

    provider = EmbedderProvider(_cfg(), loader=loader, clock=lambda: 0.0)
    raised: list[EmbeddingUnavailable] = []
    for _ in range(200):
        try:
            provider()
        except EmbeddingUnavailable as exc:
            raised.append(exc)

    def depth(exc: BaseException) -> int:
        tb, n = exc.__traceback__, 0
        while tb is not None:
            tb, n = tb.tb_next, n + 1
        return n

    assert len({id(e) for e in raised}) == 200
    assert {str(e) for e in raised} == {"embedding model unusable (files): x is missing"}
    assert depth(raised[-1]) <= depth(raised[1]) <= 3
