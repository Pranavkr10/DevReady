"""Embedding benchmark (step 5.4.3a): MiniLM on ONNX fp32 vs PyTorch.

Run from backend/ with the evaluation requirements installed::

    python -m evaluation.benchmark_embedding --model-dir <HF snapshot dir> \\
        --revision <commit sha>

``--model-dir`` is a local Hugging Face snapshot of
sentence-transformers/all-MiniLM-L6-v2 containing ``onnx/model.onnx`` (ONNX) and
``model.safetensors`` (PyTorch). Nothing is downloaded by this script.

What it measures (plan section 2.1):

- **Parity**: cosine(ONNX, PyTorch) per window over the same windows.
  Acceptance: mean >= 0.9999 and min >= 0.999.
- **Ranking parity** (NDCG@10 difference <= 0.01): needs the labelled set of
  step 5.4.4, so it is reported as ``not_run`` until then.
- **Memory**: load time, RSS after load, RSS after embedding >= 1,000 windows,
  peak RSS. Compared with the section 2.2 budgets for information.
- **Throughput**: windows/s at batch 16, 32, 64 with 1 and 2 threads.
- **Latency**: p50/p95 to embed one /match candidate of 20 repositories.
  Acceptance: p95 <= 1.5 s **on the target instance class**; numbers from
  another machine are recorded as such.

Inputs: up to 500 jobs from ``evaluation/data/corpus.json`` when it exists
(the plan's frozen sample), otherwise a fixed synthetic sample (recorded as
such). Texts follow the plan's job template and are cut into non-overlapping
128-token windows (126 content tokens + [CLS]/[SEP]), at most 16 per job. Both
backends embed exactly the same window strings.

Each backend runs in its own subprocess so that load time and memory are
measured in isolation. The report is written as JSON (never overwriting) and a
Markdown summary is printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from evaluation.backends import BACKENDS, load_backend
from evaluation.dataset import CORPUS_FILE, DEFAULT_DATA_DIR, Corpus, load_corpus

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
WINDOW_TOKENS = 128
CONTENT_TOKENS = WINDOW_TOKENS - 2  # [CLS] and [SEP]
MAX_WINDOWS = 16
SAMPLE_SIZE = 500
SAMPLE_SEED = 5430
BATCH_SIZES: tuple[int, ...] = (16, 32, 64)
THREADS: tuple[int, ...] = (1, 2)
PRIMARY_THREADS = 2
PRIMARY_BATCH = 32
THROUGHPUT_WINDOWS = 1024
CANDIDATE_REPOSITORIES = 20
LATENCY_REPEATS = 20
LATENCY_WARMUP = 2

PARITY_MEAN_MIN = 0.9999
PARITY_MIN_MIN = 0.999
LATENCY_P95_MAX_SECONDS = 1.5
WEB_RSS_BUDGET_MB = 1200
CRON_RSS_BUDGET_MB = 1400

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_FAILED = 4


# --- inputs ---------------------------------------------------------------------


def job_input_text(title: str, skills: Sequence[str], description: str) -> str:
    """The plan's job template (section 2.6, item 1)."""
    return f"{title}\nSkills: {', '.join(sorted(set(skills)))}\n{description}"


def corpus_sample(corpus: Corpus, size: int = SAMPLE_SIZE, seed: int = SAMPLE_SEED) -> list[str]:
    jobs = sorted(corpus.jobs, key=lambda job: job.job_id)
    if len(jobs) > size:
        jobs = random.Random(seed).sample(jobs, size)
        jobs.sort(key=lambda job: job.job_id)
    return [
        job_input_text(
            job.title, (*job.required_skills, *job.preferred_skills), job.description_clean
        )
        for job in jobs
    ]


_WORDS = (
    "python fastapi django flask postgresql redis kafka docker kubernetes terraform aws azure "
    "gcp react typescript javascript node vue angular java spring kotlin go rust graphql rest "
    "microservices ci cd testing pytest airflow spark pandas sql etl machine learning pipelines "
    "monitoring observability security agile team ownership customers product platform data "
    "backend frontend fullstack mobile ios android linux bash git scalable reliable services "
    "design review mentor collaborate deliver improve maintain build deploy operate analyse"
).split()


def synthetic_sample(size: int = SAMPLE_SIZE, seed: int = SAMPLE_SEED) -> list[str]:
    """Deterministic job-like texts with a realistic spread of lengths (40-900 words)."""
    rng = random.Random(seed)
    texts = []
    for i in range(size):
        skills = rng.sample(_WORDS[:40], 4)
        sentences = []
        for _ in range(rng.randint(4, 60)):
            words = [rng.choice(_WORDS) for _ in range(rng.randint(6, 18))]
            sentences.append(" ".join(words).capitalize() + ".")
        texts.append(job_input_text(f"Engineer {i}", skills, " ".join(sentences)))
    return texts


def synthetic_candidate(seed: int = SAMPLE_SEED) -> list[str]:
    """One /match candidate: 20 repository texts (plan section 2.6 template)."""
    rng = random.Random(seed + 1)
    repos = []
    for i in range(CANDIDATE_REPOSITORIES):
        readme = " ".join(rng.choice(_WORDS) for _ in range(rng.randint(30, 600)))
        repos.append(
            f"repo-{i}\nA project.\nLanguages: {', '.join(rng.sample(_WORDS[:12], 2))}\n"
            f"Dependencies: {', '.join(rng.sample(_WORDS, 5))}\n{readme}"
        )
    return repos


# --- windows ----------------------------------------------------------------------


class Windower(Protocol):
    def windows(self, text: str) -> list[str]: ...


@dataclass(frozen=True)
class WhitespaceWindower:
    """Words as tokens; for tests and the fake backend."""

    content_tokens: int = CONTENT_TOKENS
    max_windows: int = MAX_WINDOWS

    def windows(self, text: str) -> list[str]:
        words = text.split()
        chunks = [
            " ".join(words[i : i + self.content_tokens])
            for i in range(0, len(words), self.content_tokens)
        ]
        return chunks[: self.max_windows]


class TokenizerWindower:
    """Wordpiece windows from the model's tokenizer, sliced out of the original text."""

    def __init__(
        self,
        tokenizer_file: Path,
        content_tokens: int = CONTENT_TOKENS,
        max_windows: int = MAX_WINDOWS,
    ) -> None:
        from tokenizers import Tokenizer

        self._tokenizer = Tokenizer.from_file(str(tokenizer_file))
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        self.content_tokens = content_tokens
        self.max_windows = max_windows

    def windows(self, text: str) -> list[str]:
        offsets = self._tokenizer.encode(text, add_special_tokens=False).offsets
        out = []
        for i in range(0, len(offsets), self.content_tokens):
            chunk = offsets[i : i + self.content_tokens]
            out.append(text[chunk[0][0] : chunk[-1][1]])
            if len(out) == self.max_windows:
                break
        return out


def build_windows(texts: Sequence[str], windower: Windower) -> list[str]:
    return [window for text in texts for window in windower.windows(text)]


# --- statistics -----------------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile, q in [0, 100]."""
    if not values:
        raise ValueError("no values")
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def parity(a: np.ndarray, b: np.ndarray) -> dict[str, float]:
    """Per-row cosine of two (n, dim) matrices of L2-normalized rows."""
    if a.shape != b.shape or a.shape[0] == 0:
        raise ValueError(f"cannot compare shapes {a.shape} and {b.shape}")
    cos = np.sum(a.astype(np.float64) * b.astype(np.float64), axis=1)
    return {
        "windows": int(a.shape[0]),
        "mean": float(cos.mean()),
        "min": float(cos.min()),
        "p01": float(np.percentile(cos, 1)),
    }


def acceptance(report: dict[str, Any]) -> dict[str, Any]:
    """Verdicts against the plan's thresholds; never more than the data supports."""
    verdicts: dict[str, Any] = {}
    par = report.get("parity")
    if par is None:
        verdicts["parity"] = {"status": "not_run", "reason": "needs both onnx and torch"}
    else:
        ok = par["mean"] >= PARITY_MEAN_MIN and par["min"] >= PARITY_MIN_MIN
        verdicts["parity"] = {
            "status": "pass" if ok else "fail",
            "rule": f"mean >= {PARITY_MEAN_MIN} and min >= {PARITY_MIN_MIN}",
        }
    verdicts["ranking_parity"] = {
        "status": "not_run",
        "reason": "needs the labelled evaluation set (step 5.4.4)",
    }
    onnx = report["backends"].get("onnx", {}).get(str(PRIMARY_THREADS))
    if onnx is None:
        verdicts["latency"] = {"status": "not_run", "reason": "onnx not benchmarked"}
        verdicts["memory"] = {"status": "not_run", "reason": "onnx not benchmarked"}
    else:
        p95 = onnx["latency_seconds"]["p95"]
        verdicts["latency"] = {
            "status": "pass" if p95 <= LATENCY_P95_MAX_SECONDS else "fail",
            "rule": f"p95 <= {LATENCY_P95_MAX_SECONDS} s on the target instance class",
            "p95_seconds": p95,
            "note": "measured on this machine; the target instance is not chosen yet (Q2)",
        }
        peak = onnx["memory_mb"].get("peak")
        verdicts["memory"] = {
            "status": "recorded",
            "peak_rss_mb": peak,
            "web_budget_mb": WEB_RSS_BUDGET_MB,
            "cron_budget_mb": CRON_RSS_BUDGET_MB,
            "note": "benchmark process only; the web process adds FastAPI and SQLAlchemy",
        }
    return verdicts


# --- worker (runs in a subprocess per backend and thread count) -------------------


def _rss_mb() -> dict[str, float | None]:
    try:
        import psutil
    except ImportError:
        return {"rss": None, "peak": None}
    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None)  # Windows
    if peak is None:
        import resource  # POSIX: ru_maxrss in KiB on Linux

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    return {"rss": info.rss / 2**20, "peak": peak / 2**20}


def run_worker(
    *,
    backend: str,
    model_dir: Path | None,
    threads: int,
    windows: list[str],
    candidate_windows: list[list[str]],
    primary: bool,
    vectors_out: Path | None,
) -> dict[str, Any]:
    before = _rss_mb()
    start = time.perf_counter()
    embedder = load_backend(backend, model_dir, threads=threads)
    load_seconds = time.perf_counter() - start
    after_load = _rss_mb()

    result: dict[str, Any] = {
        "backend": backend,
        "threads": threads,
        "dim": embedder.dim,
        "load_seconds": load_seconds,
    }

    if primary:
        vectors = embedder.embed(windows, batch_size=PRIMARY_BATCH)
        if vectors_out is not None:
            np.save(vectors_out, vectors)
    else:
        embedder.embed(windows[:THROUGHPUT_WINDOWS], batch_size=PRIMARY_BATCH)
    after_windows = _rss_mb()

    subset = windows[:THROUGHPUT_WINDOWS]
    throughput = {}
    for batch in BATCH_SIZES:
        t0 = time.perf_counter()
        embedder.embed(subset, batch_size=batch)
        elapsed = time.perf_counter() - t0
        throughput[str(batch)] = len(subset) / elapsed if elapsed > 0 else None
    result["throughput_windows_per_second"] = throughput
    result["throughput_windows"] = len(subset)

    if primary:
        flat = [w for repo in candidate_windows for w in repo]
        timings = []
        for i in range(LATENCY_WARMUP + LATENCY_REPEATS):
            t0 = time.perf_counter()
            embedder.embed(flat, batch_size=PRIMARY_BATCH)
            if i >= LATENCY_WARMUP:
                timings.append(time.perf_counter() - t0)
        result["latency_seconds"] = {
            "candidate_windows": len(flat),
            "repeats": LATENCY_REPEATS,
            "p50": percentile(timings, 50),
            "p95": percentile(timings, 95),
        }

    end = _rss_mb()
    result["memory_mb"] = {
        "before_load": before["rss"],
        "after_load": after_load["rss"],
        "after_windows": after_windows["rss"],
        "windows_embedded_before_measure": len(windows) if primary else len(subset),
        "peak": end["peak"],
    }
    return result


def _worker_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="benchmark_embedding _worker")
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--primary", action="store_true")
    parser.add_argument("--vectors-out", type=Path)
    parser.add_argument("--result-out", type=Path, required=True)
    args = parser.parse_args(argv)
    inputs = json.loads(args.inputs.read_text(encoding="utf-8"))
    result = run_worker(
        backend=args.backend,
        model_dir=args.model_dir,
        threads=args.threads,
        windows=inputs["windows"],
        candidate_windows=inputs["candidate_windows"],
        primary=args.primary,
        vectors_out=args.vectors_out,
    )
    args.result_out.write_text(json.dumps(result), encoding="utf-8")
    return 0


# --- orchestration ------------------------------------------------------------------


def _sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _package_versions() -> dict[str, str | None]:
    from importlib.metadata import PackageNotFoundError, version

    out: dict[str, str | None] = {}
    for name in ("numpy", "onnxruntime", "tokenizers", "torch", "sentence-transformers", "psutil"):
        try:
            out[name] = version(name)
        except PackageNotFoundError:
            out[name] = None
    return out


def run_benchmark(
    *,
    backends: Sequence[str],
    model_dir: Path | None,
    revision: str | None,
    texts: list[str],
    sample_source: str,
    windower: Windower,
    work_dir: Path,
    threads: Sequence[int] = THREADS,
) -> dict[str, Any]:
    windows = build_windows(texts, windower)
    candidate_windows = [windower.windows(repo) for repo in synthetic_candidate()]
    inputs_path = work_dir / "inputs.json"
    inputs_path.write_text(
        json.dumps({"windows": windows, "candidate_windows": candidate_windows}),
        encoding="utf-8",
    )
    backend_dir = Path(__file__).resolve().parents[1]

    results: dict[str, dict[str, Any]] = {}
    vectors: dict[str, np.ndarray] = {}
    for backend in backends:
        results[backend] = {}
        for thread_count in threads:
            primary = thread_count == PRIMARY_THREADS
            result_path = work_dir / f"{backend}-t{thread_count}.json"
            vectors_path = work_dir / f"{backend}.npy"
            cmd = [
                sys.executable,
                "-m",
                "evaluation.benchmark_embedding",
                "_worker",
                "--backend",
                backend,
                "--threads",
                str(thread_count),
                "--inputs",
                str(inputs_path),
                "--result-out",
                str(result_path),
            ]
            if model_dir is not None:
                cmd += ["--model-dir", str(model_dir)]
            if primary:
                cmd += ["--primary", "--vectors-out", str(vectors_path)]
            subprocess.run(cmd, cwd=backend_dir, check=True)
            results[backend][str(thread_count)] = json.loads(
                result_path.read_text(encoding="utf-8")
            )
            if primary:
                vectors[backend] = np.load(vectors_path)

    report: dict[str, Any] = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": {
            "id": MODEL_ID,
            "revision": revision,
            "onnx_sha256": _sha256(model_dir / "onnx" / "model.onnx") if model_dir else None,
            "safetensors_sha256": _sha256(model_dir / "model.safetensors") if model_dir else None,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "packages": _package_versions(),
        },
        "inputs": {
            "source": sample_source,
            "texts": len(texts),
            "windows": len(windows),
            "window_tokens": WINDOW_TOKENS,
            "max_windows_per_text": MAX_WINDOWS,
            "candidate_repositories": len(candidate_windows),
            "candidate_windows": sum(len(w) for w in candidate_windows),
        },
        "settings": {
            "batch_sizes": list(BATCH_SIZES),
            "threads": list(threads),
            "primary_threads": PRIMARY_THREADS,
            "primary_batch": PRIMARY_BATCH,
            "throughput_windows": THROUGHPUT_WINDOWS,
            "latency_repeats": LATENCY_REPEATS,
        },
        "backends": results,
        "parity": (
            parity(vectors["onnx"], vectors["torch"])
            if "onnx" in vectors and "torch" in vectors
            else None
        ),
    }
    report["acceptance"] = acceptance(report)
    return report


def format_summary(report: dict[str, Any]) -> str:
    lines = [
        f"Embedding benchmark ({report['inputs']['source']}): "
        f"{report['inputs']['texts']} texts, {report['inputs']['windows']} windows",
        "",
        "| backend | threads | load s | RSS after load MB | peak MB | "
        + " | ".join(f"win/s b{b}" for b in BATCH_SIZES)
        + " | p50 s | p95 s |",
        "|" + "---|" * (7 + len(BATCH_SIZES)),
    ]

    def fmt(value: Any, spec: str = ".1f") -> str:
        return "n/a" if value is None else format(value, spec)

    for backend, by_threads in report["backends"].items():
        for threads, r in by_threads.items():
            lat = r.get("latency_seconds") or {}
            lines.append(
                f"| {backend} | {threads} | {fmt(r['load_seconds'], '.2f')} | "
                f"{fmt(r['memory_mb']['after_load'])} | {fmt(r['memory_mb']['peak'])} | "
                + " | ".join(fmt(r["throughput_windows_per_second"][str(b)]) for b in BATCH_SIZES)
                + f" | {fmt(lat.get('p50'), '.3f')} | {fmt(lat.get('p95'), '.3f')} |"
            )
    par = report["parity"]
    if par:
        lines += [
            "",
            f"Parity over {par['windows']} windows: mean {par['mean']:.6f}, min {par['min']:.6f}",
        ]
    lines += ["", "Acceptance:"]
    for name, verdict in report["acceptance"].items():
        lines.append(f"- {name}: {verdict['status']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "_worker":
        return _worker_main(argv[1:])

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model-dir", type=Path, help="local HF snapshot directory")
    parser.add_argument("--revision", help="the snapshot's commit SHA, recorded in the report")
    parser.add_argument("--backends", default="onnx,torch", help="comma-separated: onnx,torch,fake")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_DATA_DIR / CORPUS_FILE)
    parser.add_argument("--sample-size", type=int, default=SAMPLE_SIZE)
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_DATA_DIR
        / "benchmark"
        / f"embedding-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json",
    )
    args = parser.parse_args(argv)

    backends = [b.strip() for b in args.backends.split(",") if b.strip()]
    unknown = sorted(set(backends) - set(BACKENDS))
    if unknown:
        parser.error(f"unknown backends {unknown}; known: {list(BACKENDS)}")
    if args.out.exists():
        print(f"error: {args.out} exists; choose another --out", file=sys.stderr)
        return EXIT_REFUSED

    if args.corpus.exists():
        corpus = load_corpus(args.corpus)
        texts = corpus_sample(corpus, args.sample_size)
        source = f"corpus {corpus.corpus_id} ({corpus.fingerprint})"
    else:
        texts = synthetic_sample(args.sample_size)
        source = f"synthetic (seed {SAMPLE_SEED}); no corpus at {args.corpus}"

    if backends == ["fake"]:
        windower: Windower = WhitespaceWindower()
    elif args.model_dir is None:
        parser.error("--model-dir is required for the onnx and torch backends")
    else:
        windower = TokenizerWindower(args.model_dir / "tokenizer.json")

    with tempfile.TemporaryDirectory(prefix="devready-bench-") as tmp:
        try:
            report = run_benchmark(
                backends=backends,
                model_dir=args.model_dir,
                revision=args.revision,
                texts=texts,
                sample_source=source,
                windower=windower,
                work_dir=Path(tmp),
            )
        except subprocess.CalledProcessError as exc:
            print(f"error: a benchmark worker failed ({exc})", file=sys.stderr)
            return EXIT_FAILED

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(format_summary(report))
    print(f"\nreport: {args.out}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
