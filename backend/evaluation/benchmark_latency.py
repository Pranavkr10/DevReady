"""Follow-up latency validation for step 5.4.3a: one /match candidate on ONNX fp32.

Run from backend/ with the evaluation requirements installed::

    $env:HF_HUB_OFFLINE = "1"
    python -m evaluation.benchmark_latency --model-dir <HF snapshot dir> --revision <sha>

Grid: workloads of exactly 89 and 160 windows x 2 and 4 intra-op threads x
batch 16 and 32. Each configuration runs in its own process: load, warm up,
then ``--repeats`` timed embeddings of the whole candidate. Per configuration
it records p50/p95/p99 latency, throughput, peak RSS, the process's CPU use
and the machine-wide CPU load during the timed runs.

Workloads (both deterministic):

- ``89``: the synthetic candidate of the first benchmark (20 repositories,
  READMEs of 30-600 words), so the numbers are comparable;
- ``160``: repositories whose READMEs are cut at 4,000 characters, like
  ``GITHUB_README_MAX_CHARS``. Twenty of them give 158 windows (7-8 each), so
  the first 160 windows of 22 such repositories are used.

These are measurements on this machine. They do not show how a cloud host
with the same thread count would perform.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from evaluation.backends import BACKENDS, load_backend
from evaluation.benchmark_embedding import (
    _WORDS,
    CANDIDATE_REPOSITORIES,
    MODEL_ID,
    SAMPLE_SEED,
    TokenizerWindower,
    WhitespaceWindower,
    Windower,
    _package_versions,
    _rss_mb,
    _sha256,
    synthetic_candidate,
)

WORKLOADS: tuple[int, ...] = (89, 160)
THREADS: tuple[int, ...] = (2, 4)
BATCH_SIZES: tuple[int, ...] = (16, 32)
REPEATS = 100
WARMUP = 3
README_MAX_CHARS = 4000  # GITHUB_README_MAX_CHARS
LATENCY_P95_MAX_SECONDS = 1.5

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_FAILED = 4


# --- workloads -------------------------------------------------------------------


def long_candidate(
    seed: int = SAMPLE_SEED, repositories: int = CANDIDATE_REPOSITORIES
) -> list[str]:
    """Repositories with READMEs filled up to the 4,000-character cut."""
    rng = random.Random(seed + 2)
    repos = []
    for i in range(repositories):
        words: list[str] = []
        while len(" ".join(words)) < README_MAX_CHARS:
            words.append(rng.choice(_WORDS))
        readme = " ".join(words)[:README_MAX_CHARS]
        repos.append(
            f"repo-{i}\nA project.\nLanguages: {', '.join(rng.sample(_WORDS[:12], 2))}\n"
            f"Dependencies: {', '.join(rng.sample(_WORDS, 5))}\n{readme}"
        )
    return repos


def build_workload(
    size: int, windower: Windower, *, max_extra_repositories: int = 200
) -> list[str]:
    """Exactly ``size`` windows.

    89: the first benchmark's candidate (the real tokenizer gives exactly 89).
    160: long-README repositories. If a source is short (e.g. the whitespace
    windower in tests), windows of further long-README repositories are added.
    """
    repos = (
        synthetic_candidate()
        if size <= 89
        else long_candidate(repositories=CANDIDATE_REPOSITORIES + 2)
    )
    windows = [w for repo in repos for w in windower.windows(repo)]
    if len(windows) < size:
        for repo in long_candidate(seed=SAMPLE_SEED + 1, repositories=max_extra_repositories):
            windows.extend(windower.windows(repo))
            if len(windows) >= size:
                break
    if len(windows) < size:
        raise ValueError(f"workload source has only {len(windows)} windows, need {size}")
    return windows[:size]


# --- statistics ----------------------------------------------------------------------


def latency_stats(timings: Sequence[float]) -> dict[str, float]:
    if not timings:
        raise ValueError("no timings")
    arr = np.asarray(timings, dtype=np.float64)
    return {
        "p50": float(np.percentile(arr, 50)),
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
        "min": float(arr.min()),
        "max": float(arr.max()),
        "mean": float(arr.mean()),
    }


def cpu_utilization(cpu_seconds: float, wall_seconds: float, threads: int) -> dict[str, float]:
    """Process CPU use: in cores (1.0 = one core busy) and as a share of its threads."""
    cores = cpu_seconds / wall_seconds if wall_seconds > 0 else 0.0
    return {"cores": cores, "of_threads_percent": 100.0 * cores / threads}


# --- worker ------------------------------------------------------------------------------


def run_config(
    *,
    backend: str,
    model_dir: Path | None,
    threads: int,
    batch_size: int,
    windows: list[str],
    repeats: int,
    warmup: int = WARMUP,
) -> dict[str, Any]:
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is in requirements-eval.txt
        psutil = None

    start = time.perf_counter()
    embedder = load_backend(backend, model_dir, threads=threads)
    load_seconds = time.perf_counter() - start
    for _ in range(warmup):
        embedder.embed(windows, batch_size=batch_size)

    process = psutil.Process() if psutil else None
    if psutil:
        psutil.cpu_percent(interval=None)  # start the machine-wide window
    cpu_before = sum(process.cpu_times()[:2]) if process else 0.0
    wall_start = time.perf_counter()
    timings = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        embedder.embed(windows, batch_size=batch_size)
        timings.append(time.perf_counter() - t0)
    wall = time.perf_counter() - wall_start
    cpu_after = sum(process.cpu_times()[:2]) if process else 0.0
    system_percent = psutil.cpu_percent(interval=None) if psutil else None

    stats = latency_stats(timings)
    return {
        "backend": backend,
        "threads": threads,
        "batch_size": batch_size,
        "windows": len(windows),
        "repeats": repeats,
        "warmup": warmup,
        "load_seconds": load_seconds,
        "latency_seconds": stats,
        "throughput_windows_per_second": len(windows) * repeats / wall if wall > 0 else None,
        "cpu": {
            "process": cpu_utilization(cpu_after - cpu_before, wall, threads) if process else None,
            "system_percent": system_percent,
        },
        "memory_mb": _rss_mb(),
    }


def _worker_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="benchmark_latency _worker")
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--batch-size", type=int, required=True)
    parser.add_argument("--repeats", type=int, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--result-out", type=Path, required=True)
    args = parser.parse_args(argv)
    windows = json.loads(args.inputs.read_text(encoding="utf-8"))
    result = run_config(
        backend=args.backend,
        model_dir=args.model_dir,
        threads=args.threads,
        batch_size=args.batch_size,
        windows=windows,
        repeats=args.repeats,
    )
    args.result_out.write_text(json.dumps(result), encoding="utf-8")
    return 0


# --- machine ---------------------------------------------------------------------------


def machine_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_name": None,
        "logical_cpus": os.cpu_count(),
        "physical_cores": None,
        "power_plugged": None,
        "python": platform.python_version(),
        "packages": _package_versions(),
    }
    try:
        import psutil

        info["physical_cores"] = psutil.cpu_count(logical=False)
        battery = psutil.sensors_battery()
        info["power_plugged"] = None if battery is None else battery.power_plugged
    except ImportError:  # pragma: no cover
        pass
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            info["cpu_name"] = out.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            pass
    return info


# --- orchestration ------------------------------------------------------------------------


def run_validation(
    *,
    backend: str,
    model_dir: Path | None,
    windower: Windower,
    work_dir: Path,
    workloads: Sequence[int] = WORKLOADS,
    threads: Sequence[int] = THREADS,
    batch_sizes: Sequence[int] = BATCH_SIZES,
    repeats: int = REPEATS,
) -> list[dict[str, Any]]:
    backend_dir = Path(__file__).resolve().parents[1]
    results = []
    for size in workloads:
        inputs = work_dir / f"windows-{size}.json"
        inputs.write_text(json.dumps(build_workload(size, windower)), encoding="utf-8")
        for thread_count in threads:
            for batch in batch_sizes:
                out = work_dir / f"r-{size}-t{thread_count}-b{batch}.json"
                cmd = [
                    sys.executable,
                    "-m",
                    "evaluation.benchmark_latency",
                    "_worker",
                    "--backend",
                    backend,
                    "--threads",
                    str(thread_count),
                    "--batch-size",
                    str(batch),
                    "--repeats",
                    str(repeats),
                    "--inputs",
                    str(inputs),
                    "--result-out",
                    str(out),
                ]
                if model_dir is not None:
                    cmd += ["--model-dir", str(model_dir)]
                subprocess.run(cmd, cwd=backend_dir, check=True)
                results.append(json.loads(out.read_text(encoding="utf-8")))
    return results


def format_summary(report: dict[str, Any]) -> str:
    m = report["machine"]
    lines = [
        f"Machine: {m['cpu_name'] or m['processor']}; {m['logical_cpus']} logical CPUs, "
        f"{m['physical_cores']} physical cores; power plugged: {m['power_plugged']}",
        "",
        "| windows | threads | batch | p50 s | p95 s | p99 s | win/s | process CPU (cores) | "
        "system CPU % | peak RSS MB |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def fmt(value: Any, spec: str) -> str:
        return "n/a" if value is None else format(value, spec)

    for r in report["results"]:
        lat = r["latency_seconds"]
        proc = (r["cpu"]["process"] or {}).get("cores")
        lines.append(
            f"| {r['windows']} | {r['threads']} | {r['batch_size']} | {lat['p50']:.3f} | "
            f"{lat['p95']:.3f} | {lat['p99']:.3f} | "
            f"{fmt(r['throughput_windows_per_second'], '.1f')} | {fmt(proc, '.2f')} | "
            f"{fmt(r['cpu']['system_percent'], '.1f')} | {fmt(r['memory_mb']['peak'], '.0f')} |"
        )
    lines += [
        "",
        f"p95 <= {LATENCY_P95_MAX_SECONDS} s on this machine: "
        + ", ".join(
            f"{r['windows']}w/{r['threads']}t/b{r['batch_size']}="
            + ("yes" if r["latency_seconds"]["p95"] <= LATENCY_P95_MAX_SECONDS else "no")
            for r in report["results"]
        ),
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "_worker":
        return _worker_main(argv[1:])

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model-dir", type=Path, help="local HF snapshot directory")
    parser.add_argument("--revision", help="the snapshot's commit SHA, recorded in the report")
    parser.add_argument("--backend", default="onnx", choices=("onnx", "fake"))
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent
        / "data"
        / "benchmark"
        / f"latency-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json",
    )
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")
    if args.out.exists():
        print(f"error: {args.out} exists; choose another --out", file=sys.stderr)
        return EXIT_REFUSED
    if args.backend == "fake":
        windower: Windower = WhitespaceWindower()
    elif args.model_dir is None:
        parser.error("--model-dir is required for the onnx backend")
    else:
        windower = TokenizerWindower(args.model_dir / "tokenizer.json")

    with tempfile.TemporaryDirectory(prefix="devready-latency-") as tmp:
        try:
            results = run_validation(
                backend=args.backend,
                model_dir=args.model_dir,
                windower=windower,
                work_dir=Path(tmp),
                repeats=args.repeats,
            )
        except subprocess.CalledProcessError as exc:
            print(f"error: a latency worker failed ({exc})", file=sys.stderr)
            return EXIT_FAILED

    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": {
            "id": MODEL_ID,
            "revision": args.revision,
            "onnx_sha256": (
                _sha256(args.model_dir / "onnx" / "model.onnx") if args.model_dir else None
            ),
        },
        "backend": args.backend,
        "machine": machine_info(),
        "settings": {
            "workloads": list(WORKLOADS),
            "threads": list(THREADS),
            "batch_sizes": list(BATCH_SIZES),
            "repeats": args.repeats,
            "warmup": WARMUP,
            "readme_max_chars": README_MAX_CHARS,
        },
        "results": results,
        "note": "Measured on this machine; not evidence of how a cloud host would perform.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(format_summary(report))
    print(f"\nreport: {args.out}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
