"""Embedding benchmark: inputs, windows, statistics and a full run on the fake backend.

No model files, no network: the ONNX and PyTorch backends are exercised only
by the real benchmark run (step 5.4.3a), not by the default test suite.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from evaluation import benchmark_embedding as bench
from evaluation.backends import l2_normalize, load_backend
from evaluation.dataset import Corpus, CorpusJob


def test_synthetic_inputs_are_deterministic() -> None:
    assert bench.synthetic_sample(20) == bench.synthetic_sample(20)
    assert bench.synthetic_sample(20, seed=1) != bench.synthetic_sample(20)
    assert len(bench.synthetic_candidate()) == bench.CANDIDATE_REPOSITORIES


def test_corpus_sample_uses_the_job_template_and_a_fixed_subset() -> None:
    jobs = tuple(
        CorpusJob(
            job_id=f"j{i:03d}",
            title=f"Role {i}",
            company="Acme",
            location=None,
            is_remote=False,
            url="u",
            description_clean="Builds services.",
            required_skills=("python", "sql"),
            preferred_skills=("python",),
            content_hash="h",
        )
        for i in range(30)
    )
    corpus = Corpus(corpus_id="c", exported_at=datetime(2026, 12, 1, tzinfo=UTC), jobs=jobs)

    sample = bench.corpus_sample(corpus, size=10)
    assert len(sample) == 10
    assert sample == bench.corpus_sample(corpus, size=10)
    assert sample[0].splitlines()[1] == "Skills: python, sql"  # sorted, de-duplicated
    assert len(bench.corpus_sample(corpus, size=100)) == 30


def test_whitespace_windows_are_non_overlapping_and_capped() -> None:
    windower = bench.WhitespaceWindower(content_tokens=3, max_windows=2)
    assert windower.windows("a b c d e f g") == ["a b c", "d e f"]  # "g" dropped by the cap
    assert windower.windows("") == []


def test_parity_of_identical_and_different_vectors() -> None:
    a = l2_normalize(np.random.default_rng(0).normal(size=(5, 8)))
    same = bench.parity(a, a.copy())
    assert same["windows"] == 5
    assert same["mean"] == pytest.approx(1.0) and same["min"] == pytest.approx(1.0)
    b = l2_normalize(a + np.random.default_rng(1).normal(scale=0.5, size=a.shape))
    assert bench.parity(a, b)["min"] < 0.999
    with pytest.raises(ValueError):
        bench.parity(a, a[:3])


def test_percentile_interpolates() -> None:
    assert bench.percentile([1, 2, 3, 4], 50) == pytest.approx(2.5)
    with pytest.raises(ValueError):
        bench.percentile([], 50)


def _report(parity_mean: float, parity_min: float, p95: float) -> dict:
    return {
        "parity": {"mean": parity_mean, "min": parity_min},
        "backends": {"onnx": {"2": {"latency_seconds": {"p95": p95}, "memory_mb": {"peak": 400}}}},
    }


def test_acceptance_verdicts() -> None:
    passing = bench.acceptance(_report(0.99995, 0.9995, 0.4))
    assert passing["parity"]["status"] == "pass"
    assert passing["latency"]["status"] == "pass"
    assert passing["ranking_parity"]["status"] == "not_run"
    assert passing["memory"]["status"] == "recorded"

    failing = bench.acceptance(_report(0.9998, 0.9995, 2.0))
    assert failing["parity"]["status"] == "fail"  # mean below 0.9999
    assert failing["latency"]["status"] == "fail"
    assert bench.acceptance(_report(0.99995, 0.998, 0.4))["parity"]["status"] == "fail"


def test_heavy_backends_need_a_model_dir() -> None:
    with pytest.raises(ValueError, match="--model-dir"):
        load_backend("onnx", None, threads=1)


def test_full_run_on_the_fake_backend(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "report.json"
    code = bench.main(
        [
            "--backends",
            "fake",
            "--sample-size",
            "12",
            "--corpus",
            str(tmp_path / "missing.json"),
            "--out",
            str(out),
        ]
    )
    assert code == bench.EXIT_OK
    report = json.loads(out.read_text(encoding="utf-8"))

    assert report["inputs"]["source"].startswith("synthetic")
    assert report["inputs"]["texts"] == 12
    fake = report["backends"]["fake"]
    assert set(fake) == {"1", "2"}  # one isolated worker per thread count
    primary = fake["2"]
    assert set(primary["throughput_windows_per_second"]) == {"16", "32", "64"}
    assert primary["latency_seconds"]["repeats"] == bench.LATENCY_REPEATS
    assert "latency_seconds" not in fake["1"]
    assert report["parity"] is None  # needs both onnx and torch
    assert report["acceptance"]["parity"]["status"] == "not_run"
    assert "Acceptance:" in capsys.readouterr().out

    # Never overwrites a report.
    assert bench.main(["--backends", "fake", "--out", str(out)]) == bench.EXIT_REFUSED
