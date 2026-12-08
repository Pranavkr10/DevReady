# Job embeddings (Phase 5.4.3b)

Status: **step 3 implemented and tested locally; migration 0006 not applied to any Neon database.** Design: `Claude outputs/DevReady — Phase 5.4.3b Implementation Plan.md` (revision 4).

## Commands

```powershell
cd backend
.venv\Scripts\python.exe -m app.cli embed-jobs                  # up to EMBEDDING_MAX_JOBS_PER_RUN jobs
.venv\Scripts\python.exe -m app.cli embed-jobs --max-jobs 100
.venv\Scripts\python.exe -m app.cli sync --embed                # sync, then embed, one lock hold
```

- **The model is never downloaded at run time.** `EMBEDDING_MODEL_DIR` must hold the pinned files listed in `app/services/embeddings/model_manifest.json`. `scripts/fetch_embedding_model.py` fills it, which is a download; ask before running it.
- **It needs migration 0006** on the target database.
- **`sync` without `--embed`** behaves exactly as before and never loads the model.

## What a run does

1. Loads the model (failure: exit 78, nothing written) and derives `embedding_version` from it. For the production model: `minilm-l6-v2@1110a243fdf4/onnx-fp32/pool-mean-l2/w128-o0-sent-max16/agg-mean-l2/prep1`.
2. Selects up to `--max-jobs` jobs that need embedding, newest first:
   - **eligible:** active, current `normalization_version` and `taxonomy_version`, at least one skill. This is the same rule as the corpus export, in `app/services/job_eligibility.py`;
   - **and** no row for this version, or a stored `input_hash` that differs from the current text's.
3. Works through batches of `EMBEDDING_JOB_BATCH_SIZE` jobs:
   - **all vectors are computed first**, outside any transaction;
   - then the batch is written in **one transaction**.
4. Takes the shared sync lock (`DRSY`/1) first: while a sync or another embedding run holds it, the command prints `skipped: sync in progress` and exits 75.

## Failures and resuming

| Situation | Effect |
|---|---|
| A batch's inference fails | Its jobs are retried one by one. Each success is written in its own transaction; each failure writes nothing and is listed in `failed_job_ids` |
| Any error while windowing one job (tokenizer error, no windows) | That job fails alone and stays eligible; the others continue. Windowing runs in a worker thread, so the lock heartbeat keeps running |
| Database write error | That batch's transaction rolls back (no partial rows); the run stops |
| Lock lost (heartbeat) | Checked before each batch's inference and before each write; the run stops with `lock_lost` |
| Per-run cap reached | `more_pending: true`; the next run continues. `up_to_date` then counts only the jobs scanned before the cap stopped the scan (a lower bound, not the total) |
| Ctrl-C / cancellation | The running inference is stopped and the current transaction rolls back; earlier batches stay committed. The lock is released only after any windowing or inference thread has returned; the next run resumes |

**Committed batches stay committed.** A job that wasn't embedded has no current row, so the **next run selects it again**. There is no skip list. A job that keeps failing is retried on every run and appears in every summary.

## Exit codes

0 completed · 1 partial failure or lost lock · 70 crash · 75 lock held · 78 configuration error (unusable model or lock URL). For `sync --embed`, the more severe of the two steps (70 > 78 > 1 > 0). An embedding failure never hides the sync's result.

## Output

- **stdout:** the result as JSON. For `sync --embed`: `{"sync": …, "embed": …}`.
- **stderr:** one `job_embed_summary` JSON line, plus `job_sync_summary` for `sync`. Fields:
  - `selected`, `embedded` (committed writes only), `failed`, `up_to_date` (see the cap note above), `more_pending`;
  - `windows`, `truncated_jobs`, `window_count_p50/p95/max`;
  - `lock_lost`, `partial_failure`;
  - `failed_job_ids` (at most 20), `errors` (step, class name and job ID);
  - `embedding_version`, `trigger`, `final_outcome`, `duration_seconds`.
- **Never logged:** job text, window text, vectors or exception messages.
- **`sync --embed` timing:** the sync summary's `duration_seconds` includes the embedding step, because the summary is logged when the lock is released.

## Tests

| Run | What it covers |
|---|---|
| Default `pytest` | Workflow (`test_job_embedder.py`), CLI (`test_embed_cli.py`), migration 0006 on SQLite and as PostgreSQL DDL (`test_migrations.py`) |
| `pytest -m model` with `DEVREADY_TEST_MODEL_DIR` | `test_embed_jobs_model.py`: real vectors carry the production `embedding_version` |
| `pytest -m postgres` with `DEVREADY_TEST_POSTGRES_URL` on a branch at `0006` | `test_postgres_embeddings.py`: CHECKs, unique key and cascade, all rolled back |
