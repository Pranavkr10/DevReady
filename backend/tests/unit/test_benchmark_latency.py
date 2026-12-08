"""Latency validation: workloads, statistics and a full run on the fake backend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation import benchmark_latency as bl
from evaluation.benchmark_embedding import WhitespaceWindower


def test_workloads_have_exactly_the_requested_window_counts() -> None:
    windower = WhitespaceWindower()
    small = bl.build_workload(89, windower)
    large = bl.build_workload(160, windower)
    assert (len(small), len(large)) == (89, 160)
    assert small == bl.build_workload(89, windower)  # deterministic
    with pytest.raises(ValueError, match="only"):
        bl.build_workload(10_000, windower)


def test_long_readmes_are_cut_at_4000_characters() -> None:
    for repo in bl.long_candidate():
        readme = repo.split("\n", 4)[4]
        assert len(readme) == bl.README_MAX_CHARS


def test_latency_stats_include_p99() -> None:
    stats = bl.latency_stats([float(i) for i in range(1, 101)])
    assert stats["p50"] == pytest.approx(50.5)
    assert stats["p95"] == pytest.approx(95.05)
    assert stats["p99"] == pytest.approx(99.01)
    assert (stats["min"], stats["max"]) == (1.0, 100.0)
    with pytest.raises(ValueError):
        bl.latency_stats([])


def test_cpu_utilization_in_cores_and_share_of_threads() -> None:
    util = bl.cpu_utilization(cpu_seconds=3.0, wall_seconds=2.0, threads=2)
    assert util == {"cores": 1.5, "of_threads_percent": 75.0}
    assert bl.cpu_utilization(1.0, 0.0, 2)["cores"] == 0.0


def test_full_run_on_the_fake_backend(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "latency.json"
    assert bl.main(["--backend", "fake", "--repeats", "3", "--out", str(out)]) == bl.EXIT_OK
    report = json.loads(out.read_text(encoding="utf-8"))

    configs = {(r["windows"], r["threads"], r["batch_size"]) for r in report["results"]}
    assert configs == {(w, t, b) for w in (89, 160) for t in (2, 4) for b in (16, 32)}
    for r in report["results"]:
        assert set(r["latency_seconds"]) >= {"p50", "p95", "p99"}
        assert r["repeats"] == 3
        assert r["cpu"]["process"]["cores"] >= 0
    machine = report["machine"]
    assert machine["logical_cpus"] and machine["physical_cores"]
    assert "not evidence" in report["note"]
    assert "p99 s" in capsys.readouterr().out

    assert bl.main(["--backend", "fake", "--out", str(out)]) == bl.EXIT_REFUSED
