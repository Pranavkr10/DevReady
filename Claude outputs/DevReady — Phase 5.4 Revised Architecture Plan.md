# DevReady — Phase 5.4 Revised Architecture Plan

Dec 5, 2026 · Supersedes *Phase 5.4 Consolidated Implementation Plan* · **Status: open questions decided; awaiting approval to implement**

This revision applies the seven approved decisions (embedding backend, deployment memory, Arbeitnow pagination, matching API, evaluation dataset, long-description embedding, sync advisory lock). No code, migration, Neon setting or Git staging was changed while preparing it. The only external actions were read-only: GET requests to the public Arbeitnow API (section 1) and reading public documentation (Hugging Face, PyPI, ONNX Runtime, Neon).

---

## 0. What changed since the consolidated plan

| Area | Consolidated plan | Revised plan | Source |
|---|---|---|---|
| Embedding runtime | PyTorch or ONNX, decided by a spike | **ONNX Runtime on CPU**, used through a `TextEmbedder` abstraction. PyTorch is used only as the benchmark baseline and is never installed in the production image | Decision 1 |
| Production dependencies | `sentence-transformers` plus a backend extra | `onnxruntime` + `tokenizers` + `numpy`. No `torch`, no `sentence-transformers` and no `scikit-learn` in production | Decisions 1 and 4 |
| Memory | Undecided | 2 GB web, 2 GB cron. One model per process, an inference semaphore, batched job embedding, measured RSS budgets | Decision 2 |
| Chunking | 128-token windows, 32-token overlap, 8 windows at most | 128-token windows, **no overlap**, sentence-aware packing. The chunking configuration is part of `embedding_version`. The model's maximum sequence length is checked at runtime | Decision 6 |
| Pagination | `has_next`, cap 20 | `links.next` only; cap **35** and **15 s** spacing for cron; manual API sync limited to 3 pages; de-duplication across the whole run; separate counts and outcome flags (provisional, section 2.3) | Decision 3 and the feed decision update of Dec 5 |
| `POST /analyses/match` | Open question | Moves to the hybrid engine and the eligibility rules. TF-IDF is removed from the runtime and kept only as an offline baseline | Decision 4 |
| Score components | Overlap, semantic, experience, recency | **Overlap, semantic, recency.** Experience and seniority are deferred (section 3.4) | Decided (Q5) |
| Evaluation | 8–12 profiles × 30–50 jobs, nDCG / P@10 / MRR | Owner plus 5–10 volunteers, 75–100 pairs, labels 0/1/2, P@5, P@10, R@10 and NDCG@10, with a dev/test split by profile | Decision 5 |
| Sync lock | Advisory lock on the direct URL | Same, specified precisely: a raw asyncpg connection, a refusal to use `-pooler` hosts, a heartbeat, and cleanup that is safe under cancellation | Decision 7 |
| Migrations | 0005 (6 columns), 0006 (3 tables), 0007 | 0005 (4 columns), 0006 (`job_embeddings`), 0007 (analysis versioning plus the two snapshot-embedding tables) | Consequence of the above |

---

## 1. Arbeitnow feed investigation (done, read-only)

On Dec 5, 2026, two consecutive passes fetched pages with a 1.5 s delay between requests and a generic User-Agent. Results are stored in `…/scratchpad/feed/probe.json`, outside the repository.

| Finding | Value | Consequence |
|---|---|---|
| Pages available | **More than 20**: `links.next` was still present on page 20 | **The cap of 20 is reached today.** A sync cannot claim to be a complete mirror |
| Jobs in pages 1–20 | 5,205 items, **5,128 unique slugs** | About 17× today's 301 rows in Neon. This changes embedding cost, storage and the size of the matching corpus |
| Page size | 300 items on pages 1–11, then 257, 248, then 200 on pages 14–20 | Page size is not constant. Do not derive counts from `per_page` |
| `meta.from` / `meta.to` | `from` advances by 100 per page while pages hold 300 items, and `to` always equals the item count | `meta` is unreliable. Use only `links.next` and the `data` length |
| Duplicates within one pass | **77 slugs appeared on two pages** (≈1.5 %) | Needs de-duplication across pages within a run. Today a later page silently updates the row a second time |
| Ordering | `meta.info`: "ordered by the `created_at` timestamp"; updated hourly | New jobs push older ones to later pages during a run, which explains the cross-page duplicates. Items can also be skipped across a page boundary |
| Rate limit | **HTTP 429 after ~20 requests** (pass A stopped at page 21; pass B, 5 s later, at page 6). **No `Retry-After` header** | A 20-page sync uses the whole rate-limit budget. A second sync soon after gets only a few pages |
| Payload | 1.3–2.9 MB per page, ≈ 40 MB per 20-page run | Fine for 2 GB as long as pages are processed one at a time, which they already are |
| Terms (in `meta.terms`) | Free public API; "please do not abuse"; link back appreciated; **commercial use: contact Arbeitnow and propose a monthly fee**; "By using the API, you agree to the terms of service present on Arbeitnow.com" | **Decided (Q1)**: DevReady is non-commercial; attribution link shown; contact Arbeitnow before any paid use |

**Step 5.4.0b, day 1 (Dec 5, 03:54 UTC):**
- The feed ends at **page 28**, with **5,999 unique jobs**.
- `links.next` is reliable.
- 154 jobs appear on two neighbouring pages.
- The feed is **not ordered by `created_at`**.
- No 429 at 15 s spacing.

Some rows of the table above are superseded: the feed is larger than 20 pages, and its order is not by date. Details are in `backend/docs/arbeitnow-feed.md`. Days 2 and 3 are pending.

---

## 2. Decisions turned into designs

### 2.1 Embedding backend (Decision 1)

**Abstraction** — `app/services/embeddings/base.py`

```python
class TextEmbedder(Protocol):
    model_id: str            # "sentence-transformers/all-MiniLM-L6-v2"
    revision: str            # pinned Hugging Face commit SHA
    backend: str             # "onnx-fp32" | "torch" | "fake"
    dim: int                 # 384, read from 1_Pooling/config.json
    max_seq_length: int      # read from sentence_bert_config.json (256)
    def count_tokens(self, text: str) -> int: ...
    def split_tokens(self, text: str, max_tokens: int) -> list[str]: ...
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...  # (n, dim) float32, L2-normalized
```

**Implementations**

| Class | Where | Used by |
|---|---|---|
| `OnnxMiniLMEmbedder` | `app/services/embeddings/onnx_minilm.py` | Production, web and cron. `onnxruntime.InferenceSession` on `onnx/model.onnx` (fp32, 90.4 MB) and a `tokenizers.Tokenizer` loaded from `tokenizer.json`. Mean pooling with the attention mask, then L2 normalization. This reproduces `modules.json` (Transformer → Pooling(mean) → Normalize) |
| `TorchSentenceTransformerEmbedder` | `evaluation/backends/torch_st.py` (outside `app/`) | Benchmark baseline only. Needs `requirements-eval.txt` |
| `FakeEmbedder` | `tests/fakes/embedder.py` | Default test run: deterministic hash-based vectors, no model files |

- **Model files**, pinned by revision and baked into the image at `/opt/models/all-MiniLM-L6-v2/<rev>/`: `onnx/model.onnx`, `tokenizer.json`, `tokenizer_config.json`, `config.json`, `sentence_bert_config.json`, `modules.json`, `1_Pooling/config.json`, and a `SHA256SUMS` file written at build time. The loader verifies the checksums at startup and never downloads anything (`HF_HUB_OFFLINE=1`, and no Hugging Face client in the runtime image).
- **Benchmark** (step 5.4.3a, `evaluation/benchmark_embedding.py`) compares ONNX fp32 with PyTorch on the same frozen 500-job sample:

  | Metric | Acceptance |
  |---|---|
  | Parity: cosine(ONNX, PyTorch) for each window | ≥ 0.9999 mean, ≥ 0.999 min |
  | Ranking parity on the eval set | NDCG@10 difference ≤ 0.01 |
  | Load time, peak RSS after load, RSS after 1,000 windows | Recorded; must fit section 2.2 |
  | Throughput (windows/s) at batch 16/32/64 with 1/2 threads | Recorded; sets the defaults |
  | p50/p95 latency for one `/match` candidate (20 repositories) | p95 ≤ 1.5 s on the target instance class |

  `model_qint8_avx2.onnx` (23 MB) is benchmarked only if fp32 misses a memory or latency target. It would then need a new `embedding_version`.
- No GPU code paths, and no `onnxruntime-gpu`.

### 2.2 Deployment memory (Decision 2)

| Process | Instance | Holds the model? | Workers | Budget (peak RSS, to be measured in 5.4.3a) |
|---|---|---|---|---|
| FastAPI web | 2 GB | Yes, lazily on the first embedding request, or warmed at startup when `EMBEDDING_WARMUP=true` | **1 uvicorn worker** initially; 2 only if measured peak RSS per worker ≤ 700 MB | ≤ 1.2 GB (60 % of RAM) |
| Cron (`python -m app.cli sync`) | 2 GB | Yes, for job embedding after the sync | 1 process | ≤ 1.4 GB |
| PostgreSQL | Neon, managed | — | — | — |

Estimate to be confirmed: Python + FastAPI + SQLAlchemy ≈ 150 MB; ONNX Runtime + fp32 session ≈ 250–350 MB; tokenizers ≈ 20 MB; job-vector cache (6,000 × 384 × 4 B) ≈ 9 MB. Removing `scikit-learn` and SciPy from the runtime also removes their import cost.

**Controls** (all in `app/core/config.py`):

| Setting | Default | Purpose |
|---|---|---|
| `EMBEDDING_MODEL_DIR` | `/opt/models/all-MiniLM-L6-v2/<rev>` | Baked files |
| `EMBEDDING_MODEL_REVISION` | pinned SHA | Part of the version |
| `EMBEDDING_INTRA_OP_THREADS` | 2 | ONNX `intra_op_num_threads` (the ONNX default of 0 means all physical cores) |
| `EMBEDDING_MAX_CONCURRENCY` | 1 | `asyncio.Semaphore` per process around every inference call |
| `EMBEDDING_QUEUE_TIMEOUT_SECONDS` | 10 | Waiting for the semaphore longer than this returns 503 `embedding_busy` with `Retry-After: 5` |
| `EMBEDDING_BATCH_SIZE` | 32 | Windows per ONNX call |
| `EMBEDDING_JOB_BATCH_SIZE` | 64 | Jobs per database transaction in `embed-jobs` |
| `EMBEDDING_MAX_JOBS_PER_RUN` | 2,000 | Time and memory bound per cron run; the rest carries over |
| `EMBEDDING_WARMUP` | false | Load at startup instead of on first use |

Inference runs in `anyio.to_thread.run_sync` so the event loop is never blocked. The model is a process-wide singleton (`functools.lru_cache` on the factory), the same pattern as `get_skill_taxonomy`.

**Hosting provider and plan: to be decided before 5.4.8 (Q2).** The checklist item "confirm provider, plan, vCPU count and RAM" blocks step 5.4.8.

### 2.3 Arbeitnow pagination (Decision 3, revised by the feed decision update of Dec 5)

**Status: provisional.** These values were approved on day-1 evidence (`backend/docs/arbeitnow-feed.md`). **They are not implemented until the day-2 and day-3 observations have been reviewed.**

**Facts behind the design** (day 1):
- 28 pages and 5,999 unique jobs.
- `links.next` is null on the last page, and the page after it is empty.
- 154 jobs appear on two neighbouring pages.
- The feed is not ordered by date.
- A 429 came after ~20 requests 1.5 s apart; there was none at 15 s spacing.
- 429 responses carry no `Retry-After` header.

Settings (`app/core/config.py`):

| Setting | Value | Meaning |
|---|---|---|
| `JOB_SYNC_MAX_PAGES` | **35** (was 3) | Safety cap for the CLI/cron sync; the observed feed is 28 pages |
| `JOB_SYNC_PAGE_DELAY_SECONDS` | **15** | Spacing between page requests |
| `JOB_SYNC_API_MAX_PAGES` | **3** | Upper limit for the manual `POST /api/v1/jobs/sync`; `JobSyncRequest.max_pages` gets `le=3` (was 20), so larger requests get 422 |
| `JOB_SYNC_INTERVAL_MINUTES` | 0 | The in-process scheduler stays off; with `APP_ENV=production`, any other value **fails startup** |

Changes in `JobIngestor.sync_jobs`:

1. **Follow `links.next` only.** `meta.from`, `meta.to` and `meta.per_page` are never used for paging or counting.
2. **Stop conditions**, in this order:
   - `next` is null → `feed_end_reached`;
   - the page returned 0 items → `feed_end_reached`, plus a warning if `next` was still set;
   - `pages_fetched == max_pages` while `next` is set → `cap_reached`;
   - a 429 → `rate_limited`;
   - any other failure → `partial_failure`.
3. **Pacing:** `JOB_SYNC_PAGE_DELAY_SECONDS` between requests.
4. **Run-level de-duplication:** a `seen: set[(source, external_id)]` across all pages of the run. The first occurrence is written. A repeat is skipped, not written again, and counted in `cross_page_duplicates`.
5. **Counts reported separately:**
   - `items_fetched`: raw items from all pages;
   - `unique_jobs`: after de-duplication;
   - `inserted`, `refreshed`, `content_changed`, `renormalized`;
   - `cross_page_duplicates`;
   - `not_seen_this_run`: active rows whose `last_seen_at` is older than this run. These were missed or removed, and the count is reported only when `feed_end_reached`.
6. **429:** stop at once. **No automatic retry** unless the response carries a `Retry-After` value; Arbeitnow currently sends none. Record the error, still run expiry, and return a partial result with `rate_limited = true`.
7. **Outcome fields:**
   - `outcome`: one of `feed_end_reached`, `cap_reached`, `rate_limited`, `partial_failure`;
   - `pages_fetched`, `cap_reached`, `rate_limited`, `partial_failure`, `errors`.

   A `cap_reached` run writes a WARNING log line (`event="job_sync_cap_reached"`).
8. **Wording:** responses and logs say "N pages / M unique jobs fetched". They never say "complete" or "mirror", even when the feed end was reached, because the feed changes while it is read.
9. **A run with `start_page > 1`** is reported as `partial` and is never counted as reaching the feed end.

**Scheduling:**
- Full ingestion runs only through `python -m app.cli sync` on the cron instance, **every 6 hours**. A full run is ≈ 28 × 15 s ≈ 7 min and ≈ 46 MB.
- The HTTP endpoint is limited to 3 pages (≈ 30 s), for manual checks only.
- Both paths take the same advisory lock (section 2.7).

**Mutable feed and recovery of missed jobs:**
- Pages are rebuilt while a run reads them, so a job can be skipped when it moves across a page boundary. A run is therefore never treated as a consistent snapshot.
- Recovery is built in. A job is expired only when it has not been seen for `JOB_EXPIRATION_DAYS` = 30 days, which is about 120 consecutive 6-hour runs. A job missed by one run is refreshed by the next run that sees it, and nothing is expired because a single run missed it.
- `not_seen_this_run` makes the misses visible. Test (step 5.4.1): a job missing from run 1 because of page movement is refreshed in run 2 and is never expired in between.

### 2.4 Matching API (Decision 4)

`POST /api/v1/analyses/match` keeps its path, method and request shape, and moves to the hybrid engine.

**Eligibility** (`JobRepository.list_matchable_postings`): `is_expired = false` AND (`required_skills` or `preferred_skills` non-empty) AND `normalization_version = NORMALIZATION_VERSION` AND `taxonomy_version = taxonomy.version` AND a `job_embeddings` row with `embedding_version` = current and `input_hash` = the hash of the job's current embedding text. The request filters `keyword`, `location` and `remote` are applied in SQL on top of eligibility. Embedding scores do not depend on the rest of the corpus, so finding C8 disappears. There is no 200-row cap. Order: `published_at DESC NULLS LAST, id`.

**Score** (0–100): `100 × (w_overlap·overlap + w_semantic·semantic + w_recency·recency)`. `semantic = max(0, cos(profile_vec, job_vec))`. Provisional weights 0.50 / 0.35 / 0.15, tuned on the dev split (section 2.5). Each component is rounded to 4 decimals before weighting. Sort by `score desc, overlap desc, semantic desc, job_id asc`.

**Job vectors at request time**: the web process keeps an in-memory matrix of the eligible job vectors. It is keyed by a corpus fingerprint (`count(*)`, `max(job_embeddings.updated_at)` for the current version, plus the versions), checked by one cheap query per request and reloaded when it changes. The candidate is embedded per request, with each repository text chunked like the jobs and the activity-weighted mean normalized.

**Contract changes**, kept as small as practical:

| Element | Change | Compatibility |
|---|---|---|
| `MatchRequest` fields | Unchanged; `repositories` gets `max_length=30`, and each `readme` is truncated to `GITHUB_README_MAX_CHARS` before embedding | Bounds inference cost; requests over 30 repositories get a 422 (new) |
| `MatchWeightsPayload` | Adds `semantic`. `tfidf` stays as a **deprecated alias of `semantic`**; sending both gives a 422 | Old clients keep working |
| `MatchedJobResponse.tfidf_similarity` | Stays, type `float \| None`, always `null`, marked deprecated in OpenAPI | Field present; value changes from a float to null |
| `MatchedJobResponse.semantic_similarity` | New `float` | Additive |
| `MatchResponse.total_jobs_evaluated` | Now the number of eligible jobs scored after filters | Same field, clearer meaning |
| `MatchResponse` | Adds `matcher_version`, `embedding_version`, and `jobs_excluded: {no_skills, stale_version, missing_embedding}` | Additive |
| Errors | 503 `embedding_unavailable` (model not loaded) and 503 `embedding_busy` (semaphore timeout). **No fallback to TF-IDF** | New status codes |

**TF-IDF**: `app/services/matchers/tfidf.py` moves to `evaluation/baselines/tfidf.py`. `get_tfidf_matcher` is removed from `app/api/deps.py`, and `scikit-learn` moves to `requirements-eval.txt`. A test asserts that importing `app.main` does not import `sklearn`, `torch` or `sentence_transformers`.

### 2.5 Evaluation dataset (Decision 5)

| Item | Specification |
|---|---|
| Profiles | P00 = the project owner; P01–P10 = 5–10 consenting volunteers, aiming to spread backend, frontend, data, DevOps and mobile, and junior to senior |
| Consent | Written consent per volunteer (scope: public GitHub data only, used for offline evaluation, withdrawal at any time, deleted on request). Records are kept **outside the repository** |
| Frozen inputs | (a) one corpus snapshot: the eligible job IDs, titles, skills and `description_clean` at a fixed time; (b) each profile's frozen `/match` request payload |
| Pair selection (pooling) | Per profile: the union of the top 10 from TF-IDF and the top 10 from MiniLM-hybrid on the frozen corpus, plus 2 random eligible jobs. About 12–16 pairs per profile, **75–100 pairs** across 6–7 profiles at first |
| Labels | 0 = not relevant, 1 = partial, 2 = relevant, using written guidelines in `evaluation/LABELLING.md`. The labeller is blind to which system retrieved each job. A second pass on 20 % of pairs ≥ 7 days later checks intra-rater agreement (weighted κ, reported) |
| Metrics | P@5 and P@10 (relevant = label ≥ 1, also reported strict with label = 2), Recall@10 (against all labelled relevant jobs for the profile, i.e. **pooled recall**), NDCG@10 (gain 2^rel − 1). Unlabelled jobs in a top 10 count as non-relevant, and **label coverage@10** is reported next to every number |
| Split | **By profile**: dev = P00 + 2 volunteers (weights, chunking cap); test = the rest, evaluated only once per release candidate. Test results are never used for tuning |
| Comparison | TF-IDF baseline vs MiniLM semantic-only vs hybrid, per profile and overall, with bootstrap 95 % CIs over profiles |
| Release gate | Test-split NDCG@10 (hybrid) ≥ TF-IDF, and no profile's NDCG@10 falls by more than 0.10. With fewer than 10 profiles the CI will be wide, so the owner reviews the report before release |
| Storage | `backend/evaluation/data/` is **gitignored** (volunteer data never enters Git). Committed: code, guidelines, the owner's own fixture if the owner chooses, and aggregate reports without profile identities |

### 2.6 Long-description embedding (Decision 6)

`app/services/embedding_text.py` is pure and needs no model, only the tokenizer through the `TextEmbedder` interface.

1. **Job input text**: `"{title}\nSkills: {required + preferred, sorted}\n{description_clean}"`. **Repository input text**: `"{name}\n{description}\nLanguages: …\nDependencies: …\n{readme excerpt}"`.
2. **Sentence split**: on `[.!?]` followed by whitespace, on newlines, and on bullet markers (`•`, `-`, `*` at line start). Whitespace is collapsed.
3. **Window size**: `EMBEDDING_WINDOW_TOKENS = 128` **including** `[CLS]` and `[SEP]`, so 126 content wordpieces. The model was trained on sequences limited to 128 tokens.
4. **Packing**: greedy, non-overlapping. Sentences are appended while the window stays within 126 content tokens. A single sentence longer than 126 tokens is split at wordpiece boundaries using tokenizer offsets.
5. **Window cap**: `EMBEDDING_MAX_WINDOWS = 16` (≈ 2,000 tokens). Windows past the cap are dropped and `windows_truncated = true` is stored. The cap value is tuned on the dev split only.
6. **Aggregation**: each window vector is L2-normalized by the pipeline, the window vectors are averaged without weights, and the mean is L2-normalized.
7. **Runtime verification at load**: read `max_seq_length` from `sentence_bert_config.json` (expected 256) and fail readiness unless `EMBEDDING_WINDOW_TOKENS ≤ max_seq_length`. Set tokenizer truncation to `max_seq_length` as a guard. Run one probe input of exactly `EMBEDDING_WINDOW_TOKENS` tokens through the session and check the output shape `(1, 384)`. Log the verified values at INFO.
8. **`embedding_version`**, `VARCHAR(128)`, built deterministically:
   `minilm-l6-v2@{rev[:12]}/onnx-fp32/w128-o0-sent-max16/prep1`
   (`o0` = no overlap; `prep1` = input-text template version). Any change to a component gives a new version, and old vectors are ignored rather than mixed in.
9. **`input_hash`** = SHA-256 hex of `embedding_version + "\x00" + input_text`. An unchanged job is never re-embedded.

### 2.7 Sync advisory lock (Decision 7)

`app/services/sync_lock.py`:

```python
@asynccontextmanager
async def job_sync_lock(settings) -> AsyncIterator[bool]:   # yields acquired?
```

| Aspect | Specification |
|---|---|
| Connection | **A raw `asyncpg.connect()`** on `DATABASE_MIGRATION_URL` / `DATABASE_URL_UNPOOLED` (the existing alias in `config.py`), with `application_name=devready-sync-lock` and `command_timeout=10`. It never comes from the SQLAlchemy pool, and it does nothing except lock, heartbeat and unlock |
| Pooler guard | Raise `ConfigurationError` if the host contains `-pooler`, or if the direct URL is unset while `APP_ENV=production`. On SQLite (tests only) a module-level `asyncio.Lock` is used instead |
| Lock call | `SELECT pg_try_advisory_lock(1146245209, 1)`: two-int form, namespace = `0x44525359` ("DRSY"), object 1 = job sync. **Session-level**, held for the whole run |
| Held elsewhere | The endpoint returns **HTTP 409** `{"detail": "job_sync_in_progress"}`. The CLI prints `skipped: sync in progress` and exits with code **75** (EX_TEMPFAIL) |
| Heartbeat | Every 30 s, `SELECT 1` on the lock connection. On failure the lock is presumed lost: the sync task is cancelled before its next page, and the run reports `lock_lost`. This protects against a silently dropped connection while another run starts |
| Release | `finally:` → `asyncio.shield(conn.execute("SELECT pg_advisory_unlock(1146245209, 1)"))` with a 5 s timeout → `await conn.close(timeout=5)` → on any exception, `conn.terminate()`. Closing the session releases the lock on the server in every case. `CancelledError` is re-raised after cleanup |
| Data writes | Still go through the pooled engine's sessions, one transaction per page, as today |
| Scope | Covers `sync` and `embed-jobs` when run together by `app.cli sync`. A standalone `embed-jobs` takes the same lock |
| Connection budget | +1 direct connection while a sync runs (Neon 0.25 CU allows 112 direct connections, 7 of them reserved) |

---

## 3. Implementation steps

Each step is one reviewed increment: change, targeted tests, the full suite, Ruff, the Git diff, then a stop for your review. Nothing starts until this plan is approved.

| Step | Content | Depends on | Migration |
|---|---|---|---|
| **5.4.0a** | Evaluation scaffolding: `evaluation/` package, `LABELLING.md`, metric code (P@5, P@10, R@10, NDCG@10, coverage) with unit tests, frozen-corpus export script. TF-IDF baseline moved here (copy; the runtime copy is removed in 5.4.5) | — | — |
| **5.4.0b** | Feed investigation part 2 (section 1): slow probe on three days; write `docs/arbeitnow-feed.md`. **Day 1 done; days 2 and 3 pending, at least 24 h apart** | — | — |
| **5.4.1** | Ingestion hardening: `NORMALIZATION_VERSION = 1`, `SkillTaxonomy.version`, `normalized_at`, `provider_remote`; change classification (`inserted`, `refreshed`, `content_changed`, `renormalized`); per-page error handling (C4); pagination (2.3); sync lock (2.7); `app/cli.py sync` | Pagination settings (35 pages, 15 s, API limit 3) wait for the reviewed day-2/3 results of 5.4.0b; the rest can start at once | **0005** |
| **5.4.2** | Reviewed backfill of v1 with `scripts/renormalize_jobs.py --stale-only` (dry run → review → apply with `--expected-changed-rows`) | 5.4.1 deployed | — |
| **5.4.3a** | Embedding benchmark (2.1): ONNX vs PyTorch on parity, memory, throughput and latency. **Stop: report reviewed before 5.4.3b** | 5.4.0a | — |
| **5.4.3b** | Embedding foundation: `TextEmbedder`, `OnnxMiniLMEmbedder`, `embedding_text.py`, runtime verification, `job_embeddings`, `app.cli embed-jobs` | 5.4.3a approved | **0006** |
| **5.4.4** | Label the evaluation set (owner + volunteers); dev/test split frozen | 5.4.3b (needs MiniLM rankings for pooling) | — |
| **5.4.5** | Matching engine v2 + `/match` migration (2.4); TF-IDF and `scikit-learn` removed from the runtime | 5.4.2, 5.4.3b | — |
| **5.4.6** | Persisted, versioned analyses: runner, snapshot embeddings, `POST /analyses`, `GET /analyses/{id}`, history; `job_changed` / `job_renormalized` / `job_expired` flags | 5.4.5 | **0007** |
| **5.4.7** | Weight and window-cap tuning on dev; one test-split evaluation; gate | 5.4.4, 5.4.5 | — |
| **5.4.8** | Deployment hardening: JSON logs, readiness (`SELECT 1` + model loaded), production config validation, error monitoring, Dockerfile with baked model, release command, cron, rate limits; **hosting confirmed (Q2)** | 5.4.3b onward | — |

### 3.4 Deferred from the consolidated plan

- **Experience/seniority component and the `seniority_level` / `min_years_experience` columns.** Reason: with 75–100 labelled pairs, tuning four weights would overfit. The parser would also add a second normalization change to backfill. Revisit when the labelled set reaches ~300 pairs. *Decided: deferred (Q5).*
- `sync_runs` table, re-post aliases, pgvector or a vector database (exact NumPy over ~6,000 × 384 takes about 1 ms), ETag fetches, and a separate worker. These are unchanged from the consolidated plan.

---

## 4. Database migrations: exact fields

Conventions follow the existing migrations: `revision` IDs are the file stems; names come from `NAMING_CONVENTION` in `app/core/database.py`; timestamps use `sa.DateTime(timezone=True)` in migrations and `UTCDateTime` in models; JSON uses `JSONType` (JSONB on PostgreSQL). SQLite changes use `op.batch_alter_table`.

### 4.1 `0005_job_normalization_metadata` (revises `0004_analysis`), step 5.4.1

| Table | Column | Type | Null | Default | Notes |
|---|---|---|---|---|---|
| `job_postings` | `normalization_version` | `SMALLINT` | NOT NULL | server `'0'` | 0 = written before versioning (stale) |
| `job_postings` | `taxonomy_version` | `VARCHAR(16)` | NULL | — | First 16 hex characters of the SHA-256 of `skills_taxonomy.json`; NULL = unknown (stale) |
| `job_postings` | `normalized_at` | `TIMESTAMPTZ` | NULL | — | Set whenever normalized fields are written |
| `job_postings` | `provider_remote` | `BOOLEAN` | NULL | — | Arbeitnow's raw `remote`; NULL until the job is next fetched |

- Index `ix_job_postings_versions` on (`normalization_version`, `taxonomy_version`).
- CHECK `ck_job_postings_normalization_version_non_negative`: `normalization_version >= 0`.
- No data change. On PostgreSQL 11+, adding a NOT NULL column with a constant default does not rewrite the table.
- **Downgrade**: drop the index and the check, then drop the four columns. Data in them is lost, but it can be rebuilt with the 5.4.2 backfill.

### 4.2 `0006_job_embeddings` (revises 0005), step 5.4.3b

New table `job_embeddings`:

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | `pk_job_embeddings` |
| `job_id` | `UUID` | NOT NULL | FK → `job_postings.id` **ON DELETE CASCADE** (`fk_job_embeddings_job_id_job_postings`) |
| `embedding_version` | `VARCHAR(128)` | NOT NULL | Section 2.6 item 8 |
| `input_hash` | `VARCHAR(64)` | NOT NULL | SHA-256 hex |
| `dim` | `SMALLINT` | NOT NULL | CHECK `dim BETWEEN 1 AND 4096` |
| `window_count` | `SMALLINT` | NOT NULL | CHECK `window_count >= 1` |
| `windows_truncated` | `BOOLEAN` | NOT NULL | server `false` |
| `token_count` | `INTEGER` | NOT NULL | Content tokens before the cap; CHECK `>= 0` |
| `vector` | `BYTEA` / `LargeBinary` | NOT NULL | float32 little-endian; CHECK `length(vector) = dim * 4` (portable: `length()` returns bytes for both `bytea` and SQLite blobs) |
| `created_at` | `TIMESTAMPTZ` | NOT NULL | |
| `updated_at` | `TIMESTAMPTZ` | NOT NULL | Bumped when a row is re-embedded in place; feeds the corpus fingerprint |

- Unique `uq_job_embeddings_job_id_embedding_version` (`job_id`, `embedding_version`).
- Index `ix_job_embeddings_version_updated` (`embedding_version`, `updated_at`).
- Size: ~6,000 rows × ~1.6 KB ≈ 10 MB per embedding version.
- **Downgrade**: drop the table. Vectors are recomputable with `embed-jobs`.

### 4.3 `0007_analysis_versioning` (revises 0006), step 5.4.6

**Precondition** in `upgrade()`: `SELECT count(*) FROM analysis_runs` must be 0 (it is 0 in Neon today). Otherwise the migration aborts with a message, so NOT NULL columns are never added with invented values.

| Table | Column | Type | Null | Notes |
|---|---|---|---|---|
| `analysis_runs` | `normalization_version` | `SMALLINT` | NOT NULL | |
| `analysis_runs` | `taxonomy_version` | `VARCHAR(16)` | NOT NULL | |
| `analysis_runs` | `embedding_version` | `VARCHAR(128)` | NOT NULL | |
| `analysis_runs` | `scoring_weights` | `JSON(B)` | NOT NULL | `{"overlap":…, "semantic":…, "recency":…}` |
| `analysis_runs` | `jobs_excluded` | `JSON(B)` | NOT NULL | `{"no_skills":n, "stale_version":n, "missing_embedding":n}` |
| `job_matches` | `job_content_hash` | `VARCHAR(64)` | NOT NULL | The job's `content_hash` at scoring time |
| `job_matches` | `job_normalization_version` | `SMALLINT` | NOT NULL | For the `job_renormalized` flag |
| `job_matches` | `semantic_similarity` | `FLOAT` | NOT NULL | CHECK `ck_job_matches_semantic_similarity_range`: `0 <= x <= 1` |
| `job_matches` | `tfidf_similarity` | `FLOAT` | **becomes NULL-able** | Baseline only; NULL for v2 runs |

New table `repository_snapshot_embeddings`: `id` UUID PK; `repository_snapshot_id` UUID NOT NULL FK → `repository_snapshots.id` ON DELETE CASCADE; `embedding_version` VARCHAR(128) NOT NULL; `input_hash` VARCHAR(64) NOT NULL; `dim` SMALLINT NOT NULL; `window_count` SMALLINT NOT NULL; `windows_truncated` BOOLEAN NOT NULL; `vector` BYTEA NOT NULL with the same length CHECK; `created_at` TIMESTAMPTZ NOT NULL. Unique (`repository_snapshot_id`, `embedding_version`).

New table `profile_snapshot_embeddings`: `id` UUID PK; `profile_snapshot_id` UUID NOT NULL FK → `profile_snapshots.id` ON DELETE CASCADE; `embedding_version`; `input_hash` (hash over the ordered repository input hashes and their weights); `dim`; `repo_count` SMALLINT NOT NULL CHECK `>= 0`; `vector` BYTEA NOT NULL with the length CHECK; `created_at`. Unique (`profile_snapshot_id`, `embedding_version`).

**Downgrade**: drop both tables, drop the new columns, and set `tfidf_similarity` back to NOT NULL. That last change fails if any v2 match exists. **Precondition**: downgrade only before the first persisted v2 analysis. After that, roll back by redeploying the previous image (the schema is backward-compatible) or by restoring the Neon branch (section 6).

### 4.4 Migration procedure (unchanged in principle; each step needs your go-ahead)

1. Locally: `alembic upgrade head → downgrade -1 → upgrade head` on SQLite (`tests/integration/test_migrations.py`).
2. Create the Neon branch `pre-000N-<date>` from production as a restore point.
3. On a Neon test branch, run `alembic upgrade head` with `DATABASE_URL_UNPOOLED`, then `scripts/db_check.py` and `pytest -m postgres`.
4. On production, the same command runs as the release step, before the new web image takes traffic.

---

## 5. Affected files

Paths are relative to `backend/`.

### 5.1 Existing files

| File | Change | Step |
|---|---|---|
| `app/models/job.py` | 4 columns (0005) | 5.4.1 |
| `app/services/job_ingestor.py` | `NORMALIZATION_VERSION`, stamping, `provider_remote`, per-page errors, pagination policy, run-level de-duplication, pacing, new result fields | 5.4.1 |
| `app/repositories/job_repository.py` | Change classification; version stamping in `_apply_record`; `list_matchable_postings`; stale counts | 5.4.1, 5.4.5 |
| `app/services/taxonomy.py` | `SkillTaxonomy.version` | 5.4.1 |
| `app/schemas/jobs.py` | `JobSyncResponse` new counts and flags; `MatchWeightsPayload.semantic` with the deprecated alias; `MatchedJobResponse.semantic_similarity` and nullable `tfidf_similarity`; `MatchResponse` additions; `repositories` max length | 5.4.1, 5.4.5 |
| `app/api/v1/jobs.py` | Lock + 409; new response fields | 5.4.1 |
| `app/api/v1/analyses.py` | Hybrid engine, eligibility, 503s; later the persisted endpoints | 5.4.5, 5.4.6 |
| `app/api/deps.py` | Remove `get_tfidf_matcher`; add `get_text_embedder`, `get_job_vector_cache` | 5.4.5 |
| `app/core/config.py` | `JOB_SYNC_MAX_PAGES=35`, `JOB_SYNC_PAGE_DELAY_SECONDS=15`, `JOB_SYNC_API_MAX_PAGES=3`, production guard for `JOB_SYNC_INTERVAL_MINUTES`, `EMBEDDING_*`, `MATCH_WEIGHT_SEMANTIC` (replaces `MATCH_WEIGHT_TFIDF`), production validation | 5.4.1, 5.4.3b, 5.4.5, 5.4.8 |
| `app/core/database.py` | No direct-URL engine (the lock uses raw asyncpg); unchanged unless a helper is shared | — |
| `app/services/job_scheduler.py` | Uses the lock; remains off by default | 5.4.1 |
| `app/services/matchers/base.py` | `ScoringWeights(overlap, semantic, recency)`; `JobMatchResult.semantic_similarity`; `tfidf_similarity` removed from the runtime | 5.4.5 |
| `app/services/matchers/scoring.py` | Hybrid engine, deterministic sort | 5.4.5 |
| `app/services/matchers/embeddings.py` | Placeholder becomes the semantic component (cosine against the vector cache) | 5.4.5 |
| `app/services/matchers/tfidf.py` | **Removed from `app/`** (moved to `evaluation/baselines/`) | 5.4.5 |
| `app/services/matchers/__init__.py` | Exports updated | 5.4.5 |
| `app/services/analysis_runner.py` | Placeholder becomes the runner | 5.4.6 |
| `app/models/analysis.py` | 0007 columns | 5.4.6 |
| `app/models/developer.py` | Relationships to the snapshot-embedding tables | 5.4.6 |
| `app/models/__init__.py` | Register new models | 5.4.3b, 5.4.6 |
| `app/api/v1/health.py`, `app/main.py`, `app/core/app_logging.py` | Readiness check, logging, optional warm-up | 5.4.8 |
| `scripts/renormalize_jobs.py` | `--stale-only`, `provider_remote`, version stamping | 5.4.2 |
| `requirements.txt`, `requirements-dev.txt`, `pyproject.toml` | See section 7; pytest marks `model`, `postgres`, `eval` | 5.4.3b, 5.4.5 |
| `Dockerfile` | Multi-stage build; model fetched by pinned revision in the build stage and checksummed | 5.4.8 |
| `.env.example`, `docs/database.md` | New settings; migration and backfill procedure | 5.4.1, 5.4.8 |
| `.gitignore` | `backend/evaluation/data/` | 5.4.0a |
| Tests: `tests/unit/test_matchers.py`, `tests/integration/test_job_ingestion_and_api.py`, `test_models.py`, `test_migrations.py`, `test_renormalize_script.py`, `test_taxonomy.py`, `test_job_normalization.py` | TF-IDF expectations replaced by the fake-embedder hybrid; migration round-trips; new counts | Per step |

### 5.2 New files

| File | Purpose | Step |
|---|---|---|
| `alembic/versions/0005_job_normalization_metadata.py` | 4.1 | 5.4.1 |
| `alembic/versions/0006_job_embeddings.py` | 4.2 | 5.4.3b |
| `alembic/versions/0007_analysis_versioning.py` | 4.3 | 5.4.6 |
| `app/services/sync_lock.py` | 2.7 | 5.4.1 |
| `app/cli.py` | `sync`, `embed-jobs` | 5.4.1, 5.4.3b |
| `app/services/embeddings/__init__.py`, `base.py`, `onnx_minilm.py`, `model_files.py` (checksums, config reading, runtime verification) | 2.1, 2.6 | 5.4.3b |
| `app/services/embedding_text.py` | Input text, sentence split, packing, hashes | 5.4.3b |
| `app/services/job_vector_cache.py` | Fingerprinted in-process matrix | 5.4.5 |
| `app/models/embedding.py` | `JobEmbedding`, then `RepositorySnapshotEmbedding`, `ProfileSnapshotEmbedding` | 5.4.3b, 5.4.6 |
| `app/repositories/embedding_repository.py` | Read, upsert and find stale vectors | 5.4.3b |
| `app/repositories/analysis_repository.py`, `app/schemas/analyses.py` | Persisted analyses | 5.4.6 |
| `evaluation/__init__.py`, `metrics.py`, `export_corpus.py`, `run_eval.py`, `benchmark_embedding.py`, `baselines/tfidf.py`, `backends/torch_st.py`, `LABELLING.md` | 2.1, 2.5 | 5.4.0a, 5.4.3a |
| `requirements-eval.txt` | Section 7 | 5.4.0a |
| `tests/fakes/embedder.py`; tests `test_sync_lock.py`, `test_sync_pagination.py`, `test_sync_errors.py`, `test_embedding_text.py`, `test_onnx_minilm.py` (mark `model`), `test_embed_jobs_cli.py`, `test_matchable_jobs.py`, `test_match_contract.py`, `test_runtime_imports.py`, `test_eval_metrics.py`, `test_postgres_lock.py` (mark `postgres`), `test_analysis_runner.py` | Section 8 | Per step |
| `docs/arbeitnow-feed.md`, `docs/matching.md`, `docs/deployment.md` | Findings, scoring and versions, release steps | 5.4.0b, 5.4.7, 5.4.8 |

---

## 6. Rollback procedures

| Change | Detect | Roll back | Data impact |
|---|---|---|---|
| 0005 deployed, app misbehaves | Tests, sync summary | Redeploy the previous image; the old code ignores the new columns. If the columns themselves cause harm: `alembic downgrade 0004_analysis` (direct URL) | None (columns rebuildable) |
| 5.4.2 backfill wrong | Dry-run report; `--expected-changed-rows` gate; post-apply stale count | Restore from the Neon branch `pre-backfill-v1-<date>`, created just before `--apply` | Reverted to the pre-apply state |
| Sync lock misconfigured (e.g. pooled URL) | Startup `ConfigurationError`; `pytest -m postgres` | Fix the environment variable; no data effect | None |
| Lock stuck after a crash | `pg_locks` shows `application_name=devready-sync-lock` | Session lock ends with its connection; as a last resort `SELECT pg_terminate_backend(pid)` for that PID | None |
| Pagination change overloads the provider or hits 429 | `rate_limited` in the summary | Lower `JOB_SYNC_MAX_PAGES` / raise `JOB_SYNC_PAGE_DELAY_SECONDS` / lengthen the cron interval (configuration only) | None |
| 0006 or embedding foundation faulty | Readiness check; `embed-jobs` summary | Redeploy the previous image; `alembic downgrade 0005_job_normalization_metadata` drops `job_embeddings` | Vectors recomputable |
| Model files missing or checksum fails | Readiness fails; `/match` gives 503 `embedding_unavailable` | Redeploy the previous image (files are baked per image) | None |
| Memory over budget (OOM kills) | Platform metrics; RSS logged after load | `EMBEDDING_MAX_CONCURRENCY=1`, `EMBEDDING_BATCH_SIZE` lower, `EMBEDDING_INTRA_OP_THREADS=1`, 1 worker; if still over, a larger instance (needs your approval) | None |
| Hybrid ranking worse than expected after release | Gate report; user feedback | Set `MATCH_WEIGHT_SEMANTIC=0` and bump `matcher_version` (configuration); full revert = redeploy the pre-5.4.5 image, which restores the TF-IDF `/match` because schema 0006 is backward-compatible | Stored runs keep their own versions |
| 0007 faulty | Tests; Neon branch rehearsal | Before any v2 run is stored: `alembic downgrade 0006_job_embeddings`. After: redeploy the previous image, or restore the Neon branch `pre-0007-<date>` | Runs since the branch are lost on restore |

**Order for a bad release**: (1) redeploy the previous image; (2) change configuration (weights, caps, concurrency); (3) restore the Neon branch if data is wrong; (4) downgrade a migration only if a column itself is the problem.

---

## 7. Dependencies

| File | Add | Remove | Notes |
|---|---|---|---|
| `requirements.txt` (runtime) | `onnxruntime==1.32.0` (cp312 manylinux x86_64 wheel, 27.8 MB, MIT); `tokenizers==0.23.3` (abi3 wheel); `numpy==2.5.5` (already installed transitively, now pinned directly) | `scikit-learn==1.9.1` (and SciPy, which it pulls in) | `pytest`, `pytest-asyncio` and `aiosqlite` are in `requirements.txt` today; moving them to `requirements-dev.txt` is proposed for 5.4.8 to slim the image |
| `requirements-eval.txt` (new; never in the image) | `-r requirements.txt`, `scikit-learn==1.9.1`, `sentence-transformers==6.3.0`, `torch` (CPU wheel from the PyTorch CPU index, version pinned at 5.4.3a), `psutil` (RSS measurement) | — | Benchmark and evaluation only |
| Docker build stage only | `huggingface_hub` (download by pinned revision) | — | Not in the runtime layer |
| Model | `sentence-transformers/all-MiniLM-L6-v2` at a pinned commit SHA; Apache-2.0 | — | `onnx/model.onnx` 90.4 MB fp32 |

---

## 8. Testing strategy (deltas)

- **Default run** (no model, no PostgreSQL, no network): `FakeEmbedder`. Covers chunking (sentence packing, the hard split of long sentences, non-overlap, the window cap and truncated flag), version and hash determinism, eligibility counts, the `/match` contract (deprecated `tfidf` alias, null `tfidf_similarity`, new fields, 503s), pagination (`has_next` stop, cap reached, 429, cross-page duplicates, wording), sync lock on SQLite (second acquire gives 409 and CLI exit 75; release on exception and on cancellation), runtime-import guard (no `sklearn`, `torch` or `sentence_transformers`), metric functions against hand-computed values, and migration round-trips.
- **`pytest -m model`** (locally and in the image build): checksums, runtime verification (max_seq_length 256, window 128, output shape 384), unit-norm vectors, identical output on repeat, ONNX-vs-PyTorch parity (eval requirements only).
- **`pytest -m postgres`** (against a Neon test branch, your machine): advisory lock on the direct URL blocks a second holder; the `-pooler` host is refused; the lock is released after kill/close; the CHECK constraints hold.
- **Evaluation** (`python -m evaluation.run_eval`): dev during tuning; test once per release candidate.

---

## 9. Deployment checklist additions

- ☐ **Hosting provider, plan, vCPU and RAM confirmed** (Q2); `EMBEDDING_INTRA_OP_THREADS` ≤ vCPU count
- ☐ Peak RSS measured on the target instance: web ≤ 1.2 GB, cron ≤ 1.4 GB
- ☐ Image contains the model files and `SHA256SUMS`; no `torch`, `sentence_transformers` or `sklearn` in `pip list` inside the image
- ☐ Cron: `python -m app.cli sync` every 6 h; exit code 75 is treated as "skipped", not as a failure
- ☐ `DATABASE_URL_UNPOOLED` set on the web and cron services (lock) and for the release command (Alembic)
- ☐ Sync summary shows `outcome`, `unique_jobs`, `cross_page_duplicates`, `not_seen_this_run`; alert if `rate_limited` or `cap_reached` on two runs in a row
- ☐ `JOB_SYNC_INTERVAL_MINUTES=0` on web instances (startup fails otherwise in production)
- ☐ Neon storage checked for ~6,000 jobs (raw + clean descriptions ≈ 8 KB per job ≈ 50 MB) plus vectors
- ☐ Non-commercial use recorded (Q1 decided); Arbeitnow attribution link shown in the UI
- ☐ Rate limit on `POST /api/v1/analyses/match` before any public promotion (it now runs model inference)

---

## 10. Decisions on the open questions (Dec 5, 2026)

All seven questions were answered with the recommended option.

| # | Question | Decision | Effect on the plan |
|---|---|---|---|
| **Q1** | Arbeitnow's commercial-use terms | **DevReady is non-commercial** (portfolio/learning project: no charges, no ads) | Recorded in `docs/arbeitnow-feed.md` (5.4.0b); the UI shows an Arbeitnow attribution link (checklist). If DevReady ever charges users or runs ads, contact Arbeitnow first |
| **Q2** | Hosting provider and plan | **Decide before 5.4.8**, using the 5.4.3a benchmark numbers | 5.4.8 is blocked until the provider, plan, vCPU count and RAM are confirmed; `EMBEDDING_INTRA_OP_THREADS` is set from the vCPU count then |
| **Q3** | Coverage policy | **Superseded on Dec 5 by the feed decision update** (provisional): cap 35, 15 s spacing, cron every 6 h, manual API sync at most 3 pages | Day 1 showed the feed is 28 pages and not ordered by date, so a 20-page cap would drop an arbitrary 15 %. Final after the day-2/3 review |
| **Q4** | `tfidf_similarity` in the `/match` response | **Null and deprecated for one release**, then removed | 5.4.5 ships the field as `null` with `deprecated: true` in OpenAPI; removing it is a follow-up in the release after 5.4.5 |
| **Q5** | Experience/seniority component | **Deferred** | The score is overlap + semantic + recency; no seniority columns in 0005; revisit at ~300 labelled pairs |
| **Q6** | Window cap | **16 windows** (≈ 2,000 tokens), tuned on the dev split only | `EMBEDDING_MAX_WINDOWS=16`; `max16` in `embedding_version`; a tuned change gives a new version |
| **Q7** | Volunteer evaluation data | **Gitignored local folder plus your own private backup** | `backend/evaluation/data/` is added to `.gitignore` in 5.4.0a; only code, guidelines and anonymous aggregate reports are committed |

**Nothing will be implemented, migrated, changed in Neon or staged in Git until you give explicit approval to start.**

---

### Sources

- Arbeitnow API responses, Dec 5, 2026 (`meta.info`, `meta.terms`, pagination and 429 behaviour): https://www.arbeitnow.com/api/job-board-api
- all-MiniLM-L6-v2 model card, `sentence_bert_config.json` (max_seq_length 256), `modules.json` (mean pooling + Normalize), `onnx/` file list: https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2
- ONNX Runtime threading (`intra_op_num_threads`, default = physical cores): https://onnxruntime.ai/docs/performance/tune-performance/threading.html
- PyPI: onnxruntime 1.32.0, tokenizers 0.23.3, sentence-transformers 6.3.0
- Neon connection pooling (transaction mode; no session advisory locks on pooled connections; `max_connections` by compute size): https://neon.com/docs/connect/connection-pooling
