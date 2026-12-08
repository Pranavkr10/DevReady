# Embedding benchmark: MiniLM on ONNX fp32 vs PyTorch (step 5.4.3a)

Status: **benchmark and latency follow-up run on Dec 7, 2026; awaiting owner review before step 5.4.3b.**

Raw report: `evaluation/data/benchmark/embedding-20261207T081530Z.json` (gitignored). Produced by:

```powershell
$env:HF_HUB_OFFLINE = "1"
.venv\Scripts\python.exe -m evaluation.benchmark_embedding --model-dir <snapshot dir> --revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41
```

## Setup

| Item | Value |
|---|---|
| Model | `sentence-transformers/all-MiniLM-L6-v2` (Apache-2.0), revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` (the current `main`) |
| Files | `onnx/model.onnx` 86.2 MiB (fp32), `model.safetensors` 86.7 MiB; dimension 384; `max_seq_length` 256 |
| Packages | onnxruntime 1.32.0, tokenizers 0.23.3, torch 2.15.0 (CPU), sentence-transformers 6.3.0 |
| Machine | Developer laptop: Intel i7-14700HX, 28 logical CPUs, 32 GB RAM, Windows 11, on AC power. **Not the target instance** (no host chosen yet, Q2) |
| Inputs | **Synthetic**: 500 job-like texts (fixed seed), 3,003 windows. No frozen corpus exists yet: every job is stale until the reviewed backfill runs |
| Windows | Non-overlapping, 126 wordpieces + [CLS]/[SEP] = 128 tokens, at most 16 per text; both backends embed the same strings |
| Candidate | 20 synthetic repositories = 89 windows, embedded as one `/match` request |
| Isolation | Each backend and thread count runs in its own process |

## Results

| Backend | Threads | Load (s) | RSS after load (MB) | RSS after 3,003 windows (MB) | Peak RSS (MB) | Windows/s b16 / b32 / b64 | Candidate p50 / p95 (s) |
|---|---|---|---|---|---|---|---|
| ONNX fp32 | 1 | 0.31 | 169 | — | 593 | 27.4 / 26.9 / 25.9 | — |
| ONNX fp32 | 2 | 0.40 | 169 | 381 | 600 | 55.8 / 55.3 / 54.1 | 1.642 / 1.653 |
| PyTorch | 1 | 8.26 | 496 | — | 722 | 27.6 / 27.4 / 25.9 | — |
| PyTorch | 2 | 8.22 | 498 | — | 723 | 53.0 / 54.4 / 51.0 | 1.696 / 1.731 |

**Parity** (cosine of ONNX vs PyTorch, per window, 3,003 windows): mean 1.000000, min 1.000000.

Extra check, outside the report (ONNX, same 89-window candidate, median of 8 runs): 2 threads 1.64 s, 4 threads 0.84 s, 8 threads 0.48 s.

## Against the plan's acceptance rules

| Rule | Result |
|---|---|
| Parity: mean ≥ 0.9999, min ≥ 0.999 | **Pass** (1.000000 / 1.000000) |
| Ranking parity: NDCG@10 difference ≤ 0.01 | **Not run**: needs the labelled set (5.4.4). With per-window cosine of 1.000000 a ranking difference is not expected |
| Load time, RSS, throughput | Recorded (table above) |
| Candidate p95 ≤ 1.5 s on the target instance | **Fails at 2 threads on this machine** (1.653 s). Not measured on the target instance |

## Observations

- ONNX and PyTorch give the same vectors and the same speed per thread. ONNX loads 20× faster (0.3 s vs 8.2 s) and uses about 330 MB less RSS after load.
- Throughput scales with threads (1 → 2 roughly doubles it) and does not improve with larger batches (16 is as fast as 64).
- About 27 windows/s per thread is consistent with the model's cost: a 128-token window needs on the order of 3 GFLOP.
- Memory: the ONNX process peaked at 600 MB while holding 3,003 vectors and running batch 64. The plan's web estimate (≈ 150 MB for the app + 250–350 MB for ONNX) fits within the 1.2 GB budget. This is not measured inside the web process yet.
- Latency is proportional to the number of candidate windows. The synthetic candidate has 89 windows (READMEs of 30–600 words). Real READMEs are truncated at `GITHUB_README_MAX_CHARS = 4000` characters (≈ 1,000 tokens, up to 8 windows), so a real 20-repository candidate can reach about 160 windows: ≈ 3 s at 2 threads.
- `onnx/model_qint8_avx2.onnx` does not exist at this revision, so the plan's fallback would need our own quantization and a new `embedding_version`.

## Decisions for the owner (before 5.4.3b)

1. **Latency target.** At 2 threads the 1.5 s p95 is missed even for the synthetic candidate. Options, not mutually exclusive:
   - a host with ≥ 4 vCPUs for the web process (`EMBEDDING_INTRA_OP_THREADS = 4`: 0.84 s here);
   - cap the windows per repository (e.g. 4) or per candidate, which bounds latency regardless of README length;
   - reuse stored repository-snapshot embeddings (already planned in 0007), so only changed repositories are embedded;
   - quantize to int8 ourselves (new `embedding_version`; parity must be re-measured).
2. **Re-run on the target instance** once Q2 is decided; the numbers above are from a much faster laptop.
3. **Re-run on the frozen corpus** after the backfill and export, to replace the synthetic inputs.
4. **Defaults for 5.4.3b:** `EMBEDDING_BATCH_SIZE = 16` or 32 (no gain from 64); thread count from the chosen host.

## Follow-up: latency validation (Dec 7, 2026)

Script: `evaluation/benchmark_latency.py`. Report: `evaluation/data/benchmark/latency-20261207T083139Z.json` (gitignored). Same model revision and `onnx/model.onnx` (fp32); not quantized.

**Machine:** Intel Core i7-14700HX, 20 physical cores (8 performance + 12 efficiency), 28 logical CPUs, 32 GB RAM, Windows 11, on AC power. These are laptop measurements. They do not show how a cloud host with the same thread count would perform: cloud vCPUs are often hyper-threads of slower server cores, sometimes shared.

**Method:** each configuration ran in its own process: load, 3 warm-ups, then 100 timed embeddings of the whole candidate. CPU use is the process's CPU time over the timed wall time (1.00 = one core fully busy). System CPU is the machine-wide load over the same period.

**Workloads:** exactly 89 windows (the first benchmark's synthetic candidate) and exactly 160 windows (READMEs cut at 4,000 characters; 20 repositories give 158 windows, so the first 160 windows of 22 repositories).

| Windows | Threads | Batch | p50 (s) | p95 (s) | p99 (s) | Windows/s | Process CPU (cores) | System CPU | Peak RSS (MB) |
|---|---|---|---|---|---|---|---|---|---|
| 89 | 2 | 16 | 1.627 | 1.639 | 1.645 | 54.9 | 1.98 | 8 % | 280 |
| 89 | 2 | 32 | 1.568 | 1.580 | 1.607 | 56.7 | 2.00 | 8 % | 391 |
| 89 | 4 | 16 | 0.828 | 0.847 | 0.870 | 106.9 | 4.00 | 16 % | 284 |
| 89 | 4 | 32 | 0.832 | 0.842 | 0.847 | 106.9 | 3.99 | 15 % | 391 |
| 160 | 2 | 16 | 2.841 | 2.908 | 2.915 | 56.0 | 2.00 | 8 % | 282 |
| 160 | 2 | 32 | 2.856 | 2.927 | 2.931 | 55.8 | 1.99 | 8 % | 382 |
| 160 | 4 | 16 | 1.524 | 1.538 | 1.540 | 105.1 | 3.99 | 15 % | 282 |
| 160 | 4 | 32 | 1.515 | 1.537 | 1.545 | 105.6 | 3.99 | 15 % | 383 |

The first row is a re-run. In the grid run, this configuration ran first while another command (Ruff) was running, and gave p50 1.595 s but p95 3.790 s and p99 3.884 s: a few runs took twice as long. Re-run alone (`latency-20261207-rerun-89-t2-b16.json`), it gave the values above. Both files are kept.

### Against the 1.5 s p95 target, on this machine

| | 2 threads | 4 threads |
|---|---|---|
| 89 windows | No (1.58-1.64 s) | **Yes** (0.84-0.85 s) |
| 160 windows | No (2.91-2.93 s) | No, just over (1.54 s) |

### Observations

- Latency is proportional to the number of windows: about 17.8 ms per window at 2 threads and 9.5 ms at 4 threads, whatever the workload.
- Going from 2 to 4 threads roughly halves latency (scaling ≈ 1.9×). The process kept all its threads busy (1.98-2.00 and 3.99-4.00 cores).
- Batch 16 and 32 give the same latency (within 2-4 %). Batch 16 peaks at about 280 MB RSS, batch 32 at about 385-390 MB, so batch 16 uses ~100 MB less for no loss of speed.
- p99 stays within ~3 % of p50 in every clean configuration: the variation comes from outside load, not from the model.
- No configuration with 2 threads meets the target, even for 89 windows. A realistic 160-window candidate needs more than 4 threads of this laptop's cores, or fewer windows.

### What this means for 5.4.3b (owner decisions)

1. **`EMBEDDING_BATCH_SIZE = 16`**: same latency as 32, about 100 MB less peak RSS.
2. **The 1.5 s p95 target is not met by thread count alone for 160 windows** on 2 or 4 threads here. The window count must be bounded too, or the target revised. For example, at 4 threads here, ≤ 150 windows keeps p95 under 1.5 s, and at 2 threads ≤ 80 windows does.
3. **The host's vCPU count is not decided by these numbers**, because laptop cores are not cloud vCPUs. The same script should be run on a candidate instance before Q2 is decided.
