# DevReady — Phase 5.4.3b Implementation Plan: embedding foundation (rev 4)

Status: **revision 4, approved by the owner on Dec 7, 2026. Implementation in progress, step by step with a review gate after each step (section 11).** This file replaces earlier revisions in place; the change logs below list every difference. Builds on the Phase 5.4 Revised Architecture Plan (sections 2.1, 2.2, 2.6, 2.7, 4.2) and the 5.4.3a results in `backend/docs/embedding-benchmark.md`. Facts marked *verified* were checked on Dec 7, 2026 against the installed packages and the pinned model files.

## Change log (rev 3 → rev 4)

1. **Cancellation after a timeout (sections 9.2–9.4, 9.7):**
   - `stop_reason` stays the first reason ONNX was asked to terminate.
   - A separate `caller_cancelled` flag records every caller cancellation, including one that arrives after a timeout already started the stop.
   - After the worker returns, `_resolve_outcome` re-raises `CancelledError` if the caller was cancelled; otherwise it raises `EmbeddingTimeout` for a timeout.
   - The semaphore is still released only after the worker has returned.
   - Test 3 now asserts exactly this. Test 3a (repeated cancellation) is new.

Unchanged from revision 3: everything outside section 9.

## Change log (rev 2 → rev 3)

1. **Cancellation semantics (section 9.1):** corrected. `abandon_on_cancel=False` only defers cancellation until the thread returns; it does not let the wrapper set `terminate`.
2. **New mechanism (sections 9.2–9.3):**
   - the inference runs in a separate worker task that the wrapper never cancels;
   - the caller waits through a cancellable `asyncio.wait`, so caller cancellation is detected independently of the blocked worker;
   - on timeout or cancellation the caller sets `RunOptions.terminate`, waits (shielded, in a loop) until the worker has returned, and only then releases the semaphore.
3. **Separate outcomes (section 9.4):**
   - inference timeout → `EmbeddingTimeout`;
   - caller cancellation → the original `CancelledError`;
   - ordinary error → `EmbeddingInferenceError`.
   - Intentional termination is identified by the wrapper's own `stop_reason` flag, set before `terminate`, never by parsing ONNX messages.
4. **Tests (section 9.7):**
   - a real running ONNX operation stopped by the watchdog;
   - caller cancellation triggering termination;
   - the semaphore held until the worker returned;
   - normal inference after a termination;
   - ordinary errors not classified as timeouts;
   - plus deterministic stub tests for each path.
5. **D2 decided as Option A (sections 2.3, 2.4, 12):** the hub is installed normally and never imported or used during runtime model loading. The unimportable-module test is kept, and a never-imported test is added.

Unchanged from revision 2: everything outside sections 2.3, 2.4, 8.4 (test list pointers), 9 and 12.

## Change log (rev 1 → rev 2)

1. **Lock:** restored the approved shared advisory lock (`DRSY`, object 1) for both `sync` and embedding (section 8.3). Revision 1's separate embedding key is removed; no other key is used. There is no concrete reason the shared lock is unsafe.
2. **Dependencies:** verified the exact path `tokenizers==0.23.3` → `huggingface-hub>=0.16.4,<3.0` → `hf-xet`, `httpx2` and others. Also verified that `tokenizers` loads and encodes **without** `huggingface_hub` importable, so the hub can be kept out of the runtime image (section 2.4). Decision D2 is reworded.
3. **Special tokens:** validation now resolves `[CLS]`, `[SEP]`, `[PAD]`, `[UNK]` through the tokenizer, checks their IDs (101, 102, 0, 100, *verified*) and checks real encoded output. New finding: `tokenizer.json` has truncation **and padding** at 128 built in (*verified*), so the loader must configure both explicitly (section 2.2).
4. **Version:** `embedding_version` now names pooling, normalization and window aggregation (section 6).
5. **Timeouts:** separated the queue timeout (waiting for the semaphore, `EmbeddingBusy`) from the inference timeout (a running ONNX call, a distinct `EmbeddingTimeout`). Specified how `RunOptions.terminate` stops the call and how the semaphore stays held until the inference has actually stopped (section 9).
6. **Candidate policy:** consistent wording. **Designed** in 5.4.3b (this plan), **evaluated** after 5.4.4, **implemented** in 5.4.5 (section 10).
7. **Metadata:** the README window budget never removes repository metadata. Metadata windows are counted and reported separately (section 10.2).
8. **Long sentences:** specified how splitting at wordpiece offsets is validated by re-tokenizing every piece, with a bounded back-off and tested invariants (section 4.2).
9. **Failed batches:** each batch is computed first and then written in one transaction, so successful batches stay committed and a failed batch writes no partial rows. Failed jobs have no current row, so they stay eligible and are retried. Within a run, a failing batch is retried job by job to isolate the bad job. Logs and summaries carry job IDs only, never job text or embedding exception messages (section 8.2).
10. **Gates:** every stop now requires focused tests, the full suite, Ruff (check and format) and a Git diff review, with nothing staged (section 11).
11. **Heartbeat prerequisite:** the approved 30 s lock heartbeat, missing from the 5.4.1 code, is now **prerequisite P1**: a separate correction to Phase 5.4.1, reviewed on its own, **not** part of 5.4.3b (section 0.1).

Unchanged: model revision and checksums, ONNX fp32, batch size 16, configurable threads, 128-token windows, the 16-window cap per text, and the migration 0006 schema.

## 0. Scope

**In 5.4.3b**

- The `TextEmbedder` interface, `OnnxMiniLMEmbedder` and `FakeEmbedder`.
- Model loading from a pinned local directory, verified against checksums committed to the repository.
- Job embedding text and windowing (`embedding_text.py`).
- `embedding_version` and `input_hash`.
- Migration **0006** (`job_embeddings`), prepared and tested, **not applied to Neon**.
- `python -m app.cli embed-jobs`, and an opt-in embedding step after `sync`, both under the shared sync lock.
- An inference wrapper (semaphore, thread offload, queue and inference timeouts), ready for the web process but **not wired into any route**.
- The candidate README policy **design** (section 10). No candidate code.

**Outside 5.4.3b** (each needs separate approval)

- Any Neon operation, including applying 0005 or 0006.
- Git staging and commits. The 5.4.0a and 5.4.3a work stays uncommitted.
- Changes to the production matcher or `/analyses/match` (5.4.5).
- Deployment, the Docker image and the host choice (5.4.8).
- Quantization.

### 0.1 Prerequisite P1: lock heartbeat (a separate correction to Phase 5.4.1)

- **What is missing.** The approved lock design (architecture plan, section 2.7) includes a **30 s heartbeat**: `SELECT 1` on the lock connection every 30 s. If it fails, the lock is presumed lost, the run is stopped before its next page or batch, and the run reports `lock_lost`. The 5.4.1 implementation (`app/services/sync_lock.py`) has no heartbeat.
- **Why it matters now.** With embedding, the shared lock may be held for many minutes. A silently dropped lock connection would let a second sync or embedding run start while the first still runs. Writes stay idempotent (upserts keyed by version and hash), so data isn't at risk, but exclusivity is.
- **How it is handled.** As its own correction to Phase 5.4.1:
  - its own plan, tests and review gate;
  - approved and completed **before 5.4.3b step 3**, the step that puts embedding under the lock.
- **Not implemented as part of 5.4.3b.** 5.4.3b assumes P1 is in place and does not change `sync_lock.py`.
- **Status (Dec 8, 2026): approved.** Implemented in `app/services/sync_lock.py` with an ownership check on `pg_locks`, plus check points in the sync before each page fetch and write (`lock_lost`). 7 unit and 3 sync tests pass. Reported by the owner on Dec 8, 2026: **all five PostgreSQL lock integration tests passed** on a temporary Neon test branch, including `test_heartbeat_ownership_check_is_true_while_held`.

**Accepted baseline from 5.4.3a**

| Item | Value |
|---|---|
| Backend | ONNX Runtime, CPU only |
| Model | `sentence-transformers/all-MiniLM-L6-v2`, revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, `onnx/model.onnx` fp32 |
| Batch size | 16 |
| Threads | Configurable; 4 was a laptop benchmark setting, not a default |
| Windows | 128 tokens (126 content + `[CLS]`/`[SEP]`), at most 16 per text |

## 1. Embedder interface and singleton lifecycle

**Interface** (`app/services/embeddings/base.py`):

```python
class TextEmbedder(Protocol):
    model_id: str          # "sentence-transformers/all-MiniLM-L6-v2"
    revision: str          # pinned commit SHA
    backend: str           # "onnx-fp32" | "fake"
    dim: int               # 384, from 1_Pooling/config.json
    max_seq_length: int    # 256, from sentence_bert_config.json
    def count_tokens(self, text: str) -> int: ...                       # content wordpieces, no specials, no truncation
    def split_tokens(self, text: str, max_tokens: int) -> list[str]: ...  # section 4.2
    def embed(self, texts: Sequence[str], *, run_options: RunControl | None = None) -> np.ndarray: ...
        # (n, dim) float32, L2-normalized; RunControl lets the caller stop it (section 9)
```

`embed` is synchronous and CPU-bound, and never runs on the event loop (section 9).

**Implementations**

| Class | Module | Purpose |
|---|---|---|
| `OnnxMiniLMEmbedder` | `app/services/embeddings/onnx_minilm.py` | Production. Same pooling as `evaluation/backends/onnx_fp32.py`, plus the verification in section 2 |
| `FakeEmbedder` | `tests/fakes/embedder.py` | Default tests: hash-based vectors and whitespace tokens, no model files |

The benchmark backend in `evaluation/` stays unchanged, so the 5.4.3a reports stay reproducible.

**Lifecycle**

- `get_text_embedder()` in `app/services/embeddings/factory.py` returns a process-wide singleton. It loads lazily on first use, or at startup when `EMBEDDING_WARMUP=true`.
- The singleton is built under a `threading.Lock`, so concurrent first calls load the model only once.
- `onnxruntime` and `tokenizers` are imported inside the factory. A test checks that `import app.main` loads neither.
- A failed load is cached for 60 s and then retried, so a broken directory doesn't trigger a reload on every request.
- The session is freed when the process exits.

## 2. Model loading: pinned path, checksums, special tokens, no downloads

### 2.1 Location and checksums

**Location:** `EMBEDDING_MODEL_DIR`.
- Image (5.4.8): `/opt/models/all-MiniLM-L6-v2/1110a243fdf4/`.
- Development: `backend/models/all-MiniLM-L6-v2/1110a243fdf4/`, gitignored.

**Manifest committed to the repository** (`app/services/embeddings/model_manifest.json`). Values measured on Dec 7, 2026:

| File | Bytes | SHA-256 |
|---|---|---|
| `onnx/model.onnx` | 90,405,214 | `6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452` |
| `tokenizer.json` | 466,247 | `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037` |
| `tokenizer_config.json` | 350 | `acb92769e8195aabd29b7b2137a9e6d6e25c476a4f15aa4355c233426c61576b` |
| `config.json` | 612 | `953f9c0d463486b10a6871cc2fd59f223b2c70184f49815e7efbcab5d8908b41` |
| `sentence_bert_config.json` | 53 | `fc1993fde0a95c24ec6c022539d41cf6e2f7c9721e5415d6fb6897472a9cd4b7` |
| `modules.json` | 349 | `84e40c8e006c9b1d6c122e02cba9b02458120b5fb0c87b746c41e0207cf642cf` |
| `1_Pooling/config.json` | 190 | `4be450dde3b0273bb9787637cfbd28fe04a7ba6ab9d36ac48e92b11e350ffc23` |
| `special_tokens_map.json` | 112 | `303df45a03609e4ead04bc3dc1536d0ab19b5358db685b6f3da123d05ec200e3` |

### 2.2 Load sequence

Every failure raises `EmbeddingUnavailable` (a `ConfigurationError`) with a specific message.

1. **Files:** every manifest file exists, and its size and SHA-256 match. The 90 MB file is hashed once per process; the cost is expected to be under a second and will be measured.
2. **Pipeline:** `modules.json` is exactly Transformer → Pooling (`1_Pooling`) → Normalize. `1_Pooling/config.json` has `pooling_mode_mean_tokens = true`, every other mode false, and dimension 384.
3. **Sequence length:** `sentence_bert_config.json` has `max_seq_length` 256, and `EMBEDDING_WINDOW_TOKENS` (128) ≤ 256.
4. **Tokenizers.** `Tokenizer.from_file(tokenizer.json)` is loaded twice, and **both are configured explicitly**. The file has truncation and padding at 128 built in (*verified*), and these must never apply silently:
   - **Counting tokenizer**, for `count_tokens` and `split_tokens`: `no_truncation()` and `no_padding()`.
   - **Inference tokenizer:** `enable_truncation(max_length=256)` as a guard, and `enable_padding(pad_id=<resolved [PAD]>, pad_token="[PAD]")` to the longest sequence in the batch.
   - **Check:** a probe text of more than 300 content tokens must count as more than 300. This catches leftover truncation.
5. **Special tokens.** Names come from `special_tokens_map.json` and `tokenizer_config.json`; IDs and behaviour are checked against the tokenizer itself:
   - `token_to_id` gives `[CLS]` 101, `[SEP]` 102, `[PAD]` 0 and `[UNK]` 100 (*verified*). The expected IDs are stored in the manifest. A missing token or a different ID fails the load.
   - Encoding a probe sentence with special tokens gives `ids[0] == [CLS]` and `ids[-1] == [SEP]`. `special_tokens_mask` is 1 exactly at those two positions, and `type_ids` are all 0.
   - Encoding the same sentence without special tokens has no 101 or 102, and its length is the counted length.
   - In a padded batch, padding positions have ID 0 and attention mask 0.
   - Lower-casing behaves as configured: `"Hello"` and `"hello"` encode to the same IDs (`do_lower_case = true` in `tokenizer_config.json`, *verified*).
6. **Session.** An `InferenceSession` on `CPUExecutionProvider` only: `intra_op_num_threads = EMBEDDING_INTRA_OP_THREADS`, `inter_op_num_threads = 1`, sequential execution, full graph optimization. Its inputs must be exactly `input_ids`, `attention_mask` and `token_type_ids` (*verified*).
7. **Probe.** An input of exactly 128 tokens gives an output of shape `(1, 384)`, finite and with unit norm after pooling.
8. **Log.** The verified values are logged at INFO: revision, dimension, max length, special-token IDs, threads and batch size.

### 2.3 No downloads at runtime

- The runtime code calls only `Tokenizer.from_file` and `InferenceSession(path)`, never `from_pretrained`.
- `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` are set in the process environment before the import.
- **Two tests keep the hub out of model loading:**
  - **Unimportable:** a full load with `huggingface_hub` made unimportable (`sys.modules["huggingface_hub"] = None`) passes. This is the same check run on Dec 7: *verified* that `tokenizers` loads and encodes in that state.
  - **Never imported:** in a fresh subprocess where the hub *is* installed, a full model load plus one embedding leaves `huggingface_hub` absent from `sys.modules`.

### 2.4 Dependency path (verified)

| Package | Pinned | Requires (no extras) |
|---|---|---|
| `onnxruntime` | 1.32.0 | `flatbuffers`, `numpy>=1.21.6`, `packaging`, `protobuf>=4.25.8`. **No Hugging Face packages** |
| `tokenizers` | 0.23.3 | **`huggingface-hub>=0.16.4,<3.0`** (unconditional) |
| `huggingface-hub` | 2.6.0 (resolved) | `click`, `filelock`, `fsspec`, `hf-xet` (on x86_64/amd64/arm64), `httpx2`, `packaging`, `pyyaml`, `tqdm`, `typing-extensions` |
| `httpx2` | 2.18.0 (resolved) | `anyio`, `httpcore2`, `idna`, `truststore`, `typing-extensions` |

- **Exact path:** `requirements.txt` → `tokenizers==0.23.3` → `huggingface-hub` → (`hf-xet`, `httpx2` → `httpcore2`, `truststore`, …).
- **Is it avoidable?** Not through normal resolution. Every `tokenizers` release since at least 0.20 declares the hub. 0.13.3 declares nothing, but it is far too old to use.
- **Decided (D2, Option A):** the hub is installed normally, as a declared dependency of `tokenizers`, in development and in the runtime image. `pip check` stays clean. The runtime **never imports or uses it** during model loading or inference, which the two tests in 2.3 enforce. The `--no-deps` alternative was considered and not chosen.

**New runtime pins** (`requirements.txt`, in step 2): `onnxruntime==1.32.0`, `tokenizers==0.23.3`, `numpy==2.5.5`, plus the resolved transitive pins, listed in the review.

**Getting the files (development and build only):** `scripts/fetch_embedding_model.py` downloads exactly the manifest files at the pinned revision with `huggingface_hub`, then verifies them against the manifest.

## 3. Pooling, attention mask and normalization

This reproduces `modules.json` exactly, as already validated in 5.4.3a (cosine 1.000000 against PyTorch over 3,003 windows):

1. Tokenize with special tokens, truncate to 256 (a guard; windows are ≤ 128), and pad to the longest sequence with `[PAD]` (ID 0).
2. Feed `input_ids`, `attention_mask` and `token_type_ids` as int64.
3. Take output 0, the token embeddings `(batch, seq, 384)`.
4. Mean-pool with the mask: `sum(emb * mask) / max(sum(mask), 1e-9)`, so padding never counts.
5. L2-normalize each row with `max(norm, 1e-12)`, and output float32.

Empty or whitespace-only windows are never sent; windowing drops them.

## 4. Windowing: 128-token windows, at most 16 per text

### 4.1 Pipeline

`app/services/embedding_text.py` is pure: it uses only `count_tokens` and `split_tokens`.

1. **Job input text (`prep1`):** `"{title}\nSkills: {sorted(set(required + preferred)), comma-separated}\n{description_clean}"`.
2. **Sentence split:** on `[.!?]` followed by whitespace, on newlines, and on bullet markers (`•`, `-`, `*` at the start of a line). Whitespace is collapsed and empty pieces are dropped.
3. **Packing:** greedy and non-overlapping. Sentences are appended while the window stays within **126** content tokens. A sentence over 126 tokens is split as in 4.2.
4. **Cap:** at most **16** windows. Windows past the cap are dropped, and `windows_truncated = true` and the uncapped `token_count` are recorded.
5. **Aggregation:** the window vectors are averaged without weights, then L2-normalized. One vector is stored per job.

### 4.2 Long-sentence splitting and how it is validated

**Why it needs validating.** Splitting is done on token offsets, but each piece is tokenized again on its own. That second tokenization can count differently near the cut, for example when the cut falls inside a word (a `##` continuation becomes a word start), or near accents and CJK characters.

**Algorithm** (`split_tokens(text, max_tokens=126)`):

1. Encode the sentence with the counting tokenizer: no special tokens, no truncation. Keep `offsets` and `word_ids`.
2. Choose cut points greedily so that each piece holds at most 126 tokens. **Prefer cuts at word starts**, where `word_ids` changes, never inside a word if possible.
3. If a single word is longer than 126 wordpieces (a long hash, base64 or URL), cut inside that word at token offsets.
4. Each piece is the slice `text[offset_start(first token) : offset_end(last token)]`, trimmed of whitespace.
5. **Validate each piece by tokenizing it again:** `count_tokens(piece) <= 126`.
6. **Bounded back-off:** if a piece is over 126 after re-tokenizing, move its cut back by one word (or by one token inside an over-long word) and repeat steps 4–5 for that piece. Each step removes at least one token, so it ends after at most 126 steps per piece.
7. If a piece still can't be made valid, which should never happen, raise `WindowingError` (a programming error, tested). It is never silently accepted.

**Invariants**, asserted in the tests and checked by a debug assertion in the code:

- every piece is non-empty and counts ≤ 126 tokens when re-tokenized;
- pieces are in source order and don't overlap;
- **no content is lost:** joining the pieces' non-whitespace characters gives the sentence's non-whitespace characters exactly;
- the result is deterministic.

**Tests**

- Fake tokenizer: whitespace tokens with an artificial `##` rule, so cuts inside words and the back-off path are exercised.
- Real tokenizer (marker `model`, needs `DEVREADY_TEST_MODEL_DIR`), on adversarial input:
  - a 3,000-character base64 string;
  - long URLs and paths;
  - CJK text (each character is its own word);
  - emoji (`[UNK]`) and combining accents;
  - mixed whitespace, Windows line endings, a single 2,000-token sentence;
  - 1,000 seeded random strings mixing all of these.

## 5. Batch size and threads

| Setting | Default | Notes |
|---|---|---|
| `EMBEDDING_BATCH_SIZE` | **16** | Same latency as 32 in 5.4.3a, about 100 MB lower peak RSS |
| `EMBEDDING_INTRA_OP_THREADS` | **2** | Configurable. Production validation (5.4.8) requires it to be set explicitly and ≤ the host's vCPUs |
| `EMBEDDING_MAX_CONCURRENCY` | 1 | Inferences per process at a time (section 9) |
| `EMBEDDING_QUEUE_TIMEOUT_SECONDS` | 10 | Maximum wait for the semaphore (section 9) |
| `EMBEDDING_INFERENCE_TIMEOUT_SECONDS` | 10 (web); 0 = off (CLI) | Maximum run time of one embedding call once started (section 9) |
| `EMBEDDING_JOB_BATCH_SIZE` | 64 | Jobs per database transaction in `embed-jobs` |
| `EMBEDDING_MAX_JOBS_PER_RUN` | 2,000 | Bounds one run; the rest carries over |
| `EMBEDDING_WARMUP` | false | Load at startup instead of on first use |

These are tuning values, read from the environment and never asserted in tests. Batch size and thread count are not part of `embedding_version`. Padding is masked out, so batch size should not change the vectors. 5.4.3a did not test this directly, so a model test does (section 8.4).

## 6. `embedding_version` and `input_hash`

**`embedding_version`** (VARCHAR(128)) is built deterministically from constants and names every stage that changes the stored vector:

```
minilm-l6-v2@1110a243fdf4/onnx-fp32/pool-mean-l2/w128-o0-sent-max16/agg-mean-l2/prep1
```

| Part | Meaning |
|---|---|
| `minilm-l6-v2@1110a243fdf4` | Model and pinned revision (tokenizer and weights are both pinned by the revision and the manifest) |
| `onnx-fp32` | Backend and precision |
| `pool-mean-l2` | Token pooling: attention-masked mean, then L2 normalization per window |
| `w128-o0-sent-max16` | 128-token windows, no overlap, sentence packing (4.2 splitting), at most 16 windows |
| `agg-mean-l2` | Window aggregation: unweighted mean of window vectors, then L2 normalization |
| `prep1` | Input-text template version |

That's 85 characters. A test asserts the string is built from the constants and stays within 128. Changing any stage gives a new version; old rows are ignored, never mixed in.

**`input_hash`** = SHA-256 hex of `embedding_version + "\x00" + input_text`.

- **Selection:** a job is (re-)embedded when it is eligible (8.1) and has no row for the current version, or its row's `input_hash` differs.
- **Normalization and taxonomy changes** alter the skills in the text, so they alter the hash, and the job is re-embedded.

## 7. Migration 0006 and rollback

`0006_job_embeddings`, revising `0005_job_normalization_metadata`, schema unchanged from plan section 4.2:

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | UUID | PK | `pk_job_embeddings` |
| `job_id` | UUID | NOT NULL | FK → `job_postings.id` **ON DELETE CASCADE** |
| `embedding_version` | VARCHAR(128) | NOT NULL | |
| `input_hash` | VARCHAR(64) | NOT NULL | |
| `dim` | SMALLINT | NOT NULL | CHECK `dim BETWEEN 1 AND 4096` |
| `window_count` | SMALLINT | NOT NULL | CHECK `>= 1` |
| `windows_truncated` | BOOLEAN | NOT NULL | server default `false` |
| `token_count` | INTEGER | NOT NULL | content tokens before the cap; CHECK `>= 0` |
| `vector` | BYTEA / LargeBinary | NOT NULL | float32 little-endian; CHECK `length(vector) = dim * 4` |
| `created_at`, `updated_at` | TIMESTAMPTZ | NOT NULL | `updated_at` bumped on re-embed |

- **Constraints:** unique (`job_id`, `embedding_version`); index (`embedding_version`, `updated_at`).
- **Data:** a new, empty table; no existing data touched.
- **Rollback:** `alembic downgrade 0005_job_normalization_metadata` drops the table. The vectors can be recomputed with `embed-jobs`.
- **Order on Neon:** 0005 first, still pending your approval.
- **Testing:** locally, an SQLite round trip, a drift check and the offline PostgreSQL DDL. A Neon-branch test needs your approval and is run by you. **Not applied to main in this phase.**

## 8. `embed-jobs`, retries, logging and tests

### 8.1 Command

`python -m app.cli embed-jobs`, and `python -m app.cli sync --embed`.

- **Eligible jobs:** active; current `normalization_version` and `taxonomy_version`; at least one skill. The same function as the corpus export.
- **Selection:** eligible jobs with no current-version row, or a different `input_hash`. Ordered `published_at DESC NULLS LAST, id`, at most `EMBEDDING_MAX_JOBS_PER_RUN`.
- **Writes:** transactions of `EMBEDDING_JOB_BATCH_SIZE` jobs; upsert on (`job_id`, `embedding_version`).
- **`sync --embed`:** runs the embedding step after the sync, **inside the same lock hold**, as approved. Off by default in 5.4.3b, so the existing `sync` behaviour and its tests don't change. Turning it on for cron is a 5.4.8 decision.
- **Summary:** one JSON line on stderr (`event: job_embed_summary`):
  - counts: jobs selected, embedded, failed;
  - windows, truncated jobs, and window counts p50, p95 and max;
  - `failed_job_ids` (UUIDs only, at most 20, with a total count);
  - duration and `embedding_version`.
- **Exit codes:** same scheme as `sync`. 0 done; 1 partial (some jobs failed); 70 crash; 75 lock held; 78 configuration error, such as an unusable model.

### 8.2 Failed batches stay eligible; no job text in logs

**Atomic batches:**

- For each batch of up to `EMBEDDING_JOB_BATCH_SIZE` jobs, **all vectors are computed first, outside any database transaction**. Only when every job in the batch has a vector is the batch written, in **one transaction**.
- **A successful batch stays committed**, whatever happens to later batches.
- **A failed batch writes no partial rows.** If inference fails, no transaction is opened. If the write fails, its transaction rolls back as a whole.

**Retry:**

- A job is "done" only when its row is committed. A job in a failed batch still has no current-version row (or still has the old hash), so **the next run selects it again**. No skip list and no schema change.
- **Isolation inside a run:** when a batch fails at inference, its jobs are retried **one by one** (at most `EMBEDDING_JOB_BATCH_SIZE` extra calls). Each job that succeeds is written in its own transaction. Jobs that still fail write nothing, and are counted and listed by ID in `failed_job_ids`.
- A job that keeps failing is selected again every run and shows up in every summary. It costs one slot per run and can't block the others.
- **Database write errors** roll back that batch's transaction and stop the run, as in `sync`. Earlier batches stay committed, and the failed batch's jobs stay eligible.

**Logging rules**, enforced by tests:

- Logs and summaries contain job IDs, counts and exception **class names** only.
- They never contain the job's title, skills, description, input text, window text or vectors.
- Exception **messages** from the tokenizer or ONNX Runtime are not logged or stored, because they may quote input. Tracebacks are logged as frame lists (`traceback.format_tb`) without the message line.
- Database errors already omit statement parameters (`hide_parameters=True`, 5.4.1).
- **Tests:** job descriptions contain a sentinel string. Success, partial-failure and crash paths assert that the sentinel appears in no log record and no summary.

### 8.3 Shared lock

- **`embed-jobs` and `sync` take the same lock**, `pg_try_advisory_lock(0x44525359, 1)`, through `job_sync_lock`, as approved in plan section 2.7. `sync --embed` holds it once for both steps.
- **Behaviour:** while either runs, the other gets `skipped: sync in progress` / exit 75, and the HTTP sync gets 409 as today.
- **The trade-off is accepted:** a long embedding run (the first backfill of about 5,500 jobs needs about 3 runs) blocks a manual HTTP sync for its duration.
- **One lock, one key.** No other advisory key is introduced for embedding.
- **Heartbeat:** provided by prerequisite **P1** (section 0.1), a separate 5.4.1 correction. 5.4.3b does not modify the lock code. The embedding loop checks for a lost lock between batches, using the same mechanism the sync uses between pages after P1.

### 8.4 Tests

The default run has no model and no network.

- **`embedding_text`:**
  - sentence split and bullets;
  - packing within 126 tokens, and no overlap;
  - the cap and `windows_truncated`;
  - empty input and Unicode;
  - the section 4.2 invariants and back-off path with the fake tokenizer.
- **Version and hash:** determinism; each part of the version changes it; length ≤ 128.
- **Loader**, with a fake model directory and a stub session:
  - missing file; size or hash mismatch;
  - wrong `modules.json` or pooling mode; wrong dimension; `max_seq_length` < 128;
  - a special token missing or with the wrong ID; leftover truncation (probe count capped); wrong probe shape.
- **Factory:** concurrent first calls load once; a failed load is cached and then retried; `import app.main` loads no `onnxruntime` or `tokenizers`.
- **Inference wrapper:**
  - the semaphore serializes calls;
  - a queue timeout raises `EmbeddingBusy` and never starts inference;
  - timeout, cancellation, semaphore-holding and error-classification tests as listed in section 9.7 (stub tests 1–7).
- **`embed-jobs`:**
  - selection; unchanged jobs skipped; a changed hash re-embeds;
  - the per-run cap;
  - a failing batch is isolated and its jobs stay eligible for the next run;
  - lock held gives 75 (shared with `sync`); a bad model gives 78;
  - `sync --embed` runs both under one hold;
  - the sentinel never appears in logs or the summary.
- **Migration 0006:** SQLite round trip, drift, offline PostgreSQL DDL with the CHECKs, and a PostgreSQL integration test of the cascade.
- **Model tests** (marker `model`, skipped unless `DEVREADY_TEST_MODEL_DIR` is set):
  - the real loader passes every check in 2.2;
  - the load works with `huggingface_hub` unimportable;
  - parity with the 5.4.3a PyTorch backend: mean ≥ 0.9999, min ≥ 0.999;
  - repeated runs give identical vectors;
  - batch 16 and 32 agree (cosine ≥ 0.99999);
  - the section 4.2 adversarial split tests;
  - the real-model termination tests in section 9.7 (tests 8–12).

## 9. Memory, concurrency, timeouts and cancellation in the FastAPI process

5.4.3b ships this mechanism (`EmbeddingService`); 5.4.5 wires it into `/match`.

### 9.1 Why the worker cannot be awaited directly

`anyio.to_thread.run_sync(..., abandon_on_cancel=False)` (anyio's default, *verified* in anyio 4.16) **defers** cancellation of the awaiting task until the worker thread returns. That keeps the semaphore safe, because the await never returns while the thread runs. But it also means that code awaiting the thread directly **never learns** it was cancelled while the thread is running. It has no chance to set `RunOptions.terminate`, so a cancelled request would run its inference to the end.

**Correction (Dec 8, 2026, measured with anyio 4.16):** awaiting `run_sync(..., abandon_on_cancel=False)` directly does **not** hold back a native asyncio `task.cancel()`; the awaiting task ends at once while the thread keeps running. The conclusion is the same, and stronger: never await the thread directly where a cancellation must wait for it. `EmbeddingService` already uses a separate worker task; step 3's windowing now does too (`_run_in_thread` in `job_embedder.py`).

The design therefore separates the two roles:

- the **worker task** runs the inference in a thread and is never cancelled by the wrapper;
- the **caller** waits on that task through an await that *is* cancellable, and is the one that sets `terminate`.

### 9.2 Components

- **`RunControl`**, one per call. It holds:
  - the `onnxruntime.RunOptions` passed to every `session.run` in this call;
  - `stop_reason`: `None`, `"timeout"` or `"cancelled"`. It is **the first reason ONNX was asked to terminate**, set only by the caller side and never overwritten;
  - `caller_cancelled`: a separate boolean, set to `True` **whenever** the caller side observes a cancellation, including after a timeout has already requested the stop. It is never cleared;
  - `first_cancel`: the first `CancelledError` the caller side received, kept so it can be re-raised;
  - `thread_returned`: a flag the worker thread sets in its own `finally`, used by the tests.
- **`request_stop(reason)`** sets `stop_reason` only if it is still `None` (first reason wins), then sets `run_options.terminate = True`. Calling it again is harmless. It is safe to call from the event loop while the thread runs: setting the flag is the documented way to stop a running session, and the worker only reads it.
- **`note_cancelled(exc)`** sets `caller_cancelled = True`, stores `exc` in `first_cancel` if that is still empty, then calls `request_stop("cancelled")`. If a timeout already set `stop_reason`, the reason stays `"timeout"`; the cancellation is still recorded in `caller_cancelled`.
- **`stop_reason` says why ONNX was told to stop. `caller_cancelled` says whether the caller is still waiting for an answer.** The outcome (9.4) is decided from both after the worker has returned.
- **Worker thread function** `_embed_blocking(texts, control)`:
  - for each batch of 16 windows, if `control.stop_reason` is set, raise `_Terminated` **before** calling `session.run`;
  - call `session.run(None, feeds, control.run_options)`;
  - if `session.run` raises and `control.stop_reason` is set, raise `_Terminated` (intentional stop, the ONNX exception kept as `__cause__`);
  - if it raises and `stop_reason` is not set, raise `EmbeddingInferenceError` (an ordinary error, section 9.4);
  - `finally`: set `control.thread_returned`.
- **Worker task:** `worker = asyncio.create_task(anyio.to_thread.run_sync(_embed_blocking, texts, control, abandon_on_cancel=False))`. The wrapper never cancels this task.
- **One `asyncio.Semaphore(EMBEDDING_MAX_CONCURRENCY = 1)`** per process.

### 9.3 Call sequence

```text
embed(texts):
  1. Acquire the semaphore within EMBEDDING_QUEUE_TIMEOUT_SECONDS.
     - Timeout → EmbeddingBusy. Nothing started.
     - Caller cancelled while queued → CancelledError propagates. Nothing started.
  2. control = RunControl(); worker = create_task(...)       # inference starts
  3. try:
        done = await asyncio.wait({worker}, timeout=EMBEDDING_INFERENCE_TIMEOUT_SECONDS or None)
        # asyncio.wait is cancellable and never cancels `worker`
        if worker not in done:                               # path T: inference timeout
            control.request_stop("timeout")
     except CancelledError as exc:                           # path C: caller cancelled
        control.note_cancelled(exc)                          # caller_cancelled = True
  4. finally (always):
        await _wait_until_done(worker, control)              # see below
        release the semaphore                                # only now
  5. return _resolve_outcome(worker, control)               # section 9.4
```

**`_wait_until_done(worker, control)`** waits until the worker has finished, even if the caller is cancelled (again) meanwhile:

```text
while not worker.done():
    try:
        await asyncio.shield(worker)        # waits; never cancels the worker
    except CancelledError as exc:
        control.note_cancelled(exc)         # recorded even if stop_reason is already "timeout"
    except Exception:
        pass                                # the worker's own outcome; read in step 5
```

Every cancellation the caller receives during step 3 **or** step 4 sets `caller_cancelled`. None of them ends the wait early.

The wait is bounded: the worker stops within one `session.run` after `terminate`, or before its next batch.

**Guarantee:** the semaphore is released in step 4, **after** `worker.done()` is true, that is, after the thread has left `session.run` and returned. This holds on success, ordinary error, timeout and cancellation, including cancellation during the post-timeout wait.

### 9.4 Outcomes: timeout, cancellation and ordinary errors are separate

| Situation | Who sets `terminate` | What the caller gets | HTTP (5.4.5) |
|---|---|---|---|
| Semaphore not acquired in time | Nobody (nothing started) | `EmbeddingBusy` | 503 `embedding_busy`, `Retry-After: 5` |
| Success | Nobody | The vectors | — |
| **Path T:** inference timeout, caller still waiting | The wrapper, `stop_reason = "timeout"` | `EmbeddingTimeout`, raised after the worker returned | 503 `embedding_timeout` |
| **Path C:** caller cancelled (client disconnect, shutdown, Ctrl-C in the CLI), before or **after** a timeout | The wrapper. `stop_reason = "cancelled"`, or stays `"timeout"` if the timeout came first; `caller_cancelled = True` either way | The first `CancelledError` received, re-raised after the worker returned. **Never** converted into `EmbeddingTimeout` | none: the request is gone |
| Ordinary inference error (no stop requested) | Nobody | `EmbeddingInferenceError` (exception class name kept, message not logged; section 8.2). **Never** classified as a timeout | 500 `embedding_failed` |
| Model unusable | — | `EmbeddingUnavailable` (section 2.2) | 503 `embedding_unavailable` |

**`_resolve_outcome`: applied in this order, only after the worker has returned.**

1. **`caller_cancelled` is `True`:** re-raise `control.first_cancel`. Any result, `_Terminated` or `EmbeddingInferenceError` from the worker is discarded, and the worker's exception is logged by class name only (8.2). This applies whatever `stop_reason` is.
2. **The worker raised `_Terminated`:** since the caller wasn't cancelled, the stop came from the timeout (`stop_reason == "timeout"`). Raise `EmbeddingTimeout`.
3. **The worker raised `EmbeddingInferenceError`:** re-raise it.
4. **The worker returned vectors:** return them, even if a timeout requested a stop too late to take effect (test 6).

Cancellation wins over a timeout because a cancelled caller can't receive an answer, and asyncio expects a cancelled task to end with `CancelledError`. The semaphore is released in step 4 of 9.3, before `_resolve_outcome` runs, and step 4 waits for the worker in every case. So the semaphore is held until the worker has actually returned, whichever outcome follows.

**How intentional termination is told apart from an ordinary error.**

- **The primary rule is our own flag.** An exception from `session.run` counts as termination only if `control.stop_reason` was set **before** the worker saw the exception. The worker reads the flag after catching the exception, and the wrapper sets the flag before setting `terminate`, so a terminate-induced error always finds the flag set.
- **The ONNX error message is not parsed.** ONNX Runtime's exception class and message for a terminated run are **recorded** by a model test, for documentation only.
- **Known edge case:** an ordinary error raised in the same instant that a timeout or cancellation sets the flag is reported as the timeout or cancellation. The run was being stopped anyway, so this cannot hide an error from a run that would otherwise have succeeded.

If the worker had already finished successfully when the timeout arrived, the result is returned (rule 4). If the caller was cancelled, the result is discarded and `CancelledError` is re-raised (rule 1). `terminate` is harmless at that point.

**After a termination:** each call has its own `RunOptions`, so the next call starts with `terminate = False`. The session itself is reused unchanged; a test confirms it gives normal results.

### 9.5 Settings and timing

- **Queue timeout** `EMBEDDING_QUEUE_TIMEOUT_SECONDS` (10 s): the wait for the semaphore only.
- **Inference timeout** `EMBEDDING_INFERENCE_TIMEOUT_SECONDS` (10 s web; 0 = off for the CLI): measured from step 2, after the semaphore is acquired.
- **Caller cancellation is independent of both.** It is handled even when the inference timeout is off. That is how Ctrl-C stops `embed-jobs` cleanly.
- **Worst case for one web request:** about 10 s queued, about 10 s running, then the time for the worker to stop, at most one batch of 16 windows.

### 9.6 Memory and threads

- From 5.4.3a, measured in the benchmark process: ONNX 169 MB after load, about 280 MB peak at batch 16.
- With FastAPI and SQLAlchemy (≈ 150 MB, estimated) the web process should stay well under the 1.2 GB budget. **To be measured in the real web process in 5.4.5.**
- 1 uvicorn worker; each worker would load its own model.
- `EMBEDDING_INTRA_OP_THREADS` must leave capacity for the event loop and database I/O, so ≤ vCPUs, preferably vCPUs − 1 on small hosts. Decided with the host (Q2).
- The worker runs in anyio's default thread pool, shared with FastAPI's synchronous dependencies. With concurrency 1 it uses at most one pool thread at a time.

### 9.7 Tests for this section

**Stub-session tests (default run, deterministic).** The stub `run` blocks on an event until `terminate` is set, optionally waits a further configurable delay before raising (a slow stop), and records timestamps.

1. **Timeout path:** `EmbeddingTimeout` is raised, `stop_reason == "timeout"`, `caller_cancelled` is `False`, and the stub saw `terminate`.
2. **Cancellation triggers termination:** cancel the calling task while the stub is blocked, with no timeout reached. The stub sees `terminate`. `stop_reason == "cancelled"`, `caller_cancelled` is `True`, and the caller gets `CancelledError`, not `EmbeddingTimeout`.
3. **Cancellation during the post-timeout wait:** with a slow stop of 300 ms, let the inference timeout fire, then cancel the caller during the 300 ms stop.
   - `stop_reason` stays `"timeout"` (first reason, not overwritten);
   - `caller_cancelled` is `True`;
   - the caller gets `CancelledError`, **not** `EmbeddingTimeout`;
   - it gets it only after the worker returned: the time `CancelledError` is raised and the semaphore release time are both ≥ the thread's return time.
3a. **Repeated cancellation:** cancel the caller twice during the slow stop. The wait continues until the worker returns, and the caller gets the first `CancelledError`.
4. **Semaphore held until the worker returns:** with a slow stop of 300 ms:
   - the semaphore release time is ≥ the worker thread's return time, on the timeout path and on the cancellation path;
   - a second caller queued meanwhile acquires only after that time;
   - a second caller with a short queue timeout gets `EmbeddingBusy`.
5. **Ordinary errors are not timeouts:**
   - the stub raises `RuntimeError` immediately with no stop requested, and an inference timeout configured but not elapsed. The result is `EmbeddingInferenceError`, `stop_reason` is `None`, and it is never `EmbeddingTimeout`;
   - the same error with the timeout disabled gives the same result.
6. **Already finished:** the worker completes just as the timeout fires. The result is returned and no exception is raised.
7. **No stop flag leaks:** after a timeout, the next call gets a fresh `RunControl` (`terminate` false) and succeeds.

**Real-model tests** (marker `model`, `DEVREADY_TEST_MODEL_DIR` set):

8. **A real running ONNX operation stops on the watchdog.**
   - One `session.run` over a large single batch (for example 1,024 windows, so the batch-boundary check can't be what stops it), with a 0.2 s inference timeout.
   - Expected: `EmbeddingTimeout`, and the call returns in well under the uninterrupted time, which the test measures first.
   - The ONNX exception class and message seen by the worker are recorded in the test output.
9. **Caller cancellation stops a real running operation:** the same large batch, with the calling task cancelled after 0.2 s. `CancelledError` arrives in well under the uninterrupted time, after the worker has returned.
10. **The semaphore stays held for a real stop:** in tests 8 and 9, the release time is ≥ the worker thread's return time.
11. **The next inference runs normally:** after tests 8 and 9, embedding a fixed set of texts gives vectors equal to those from a freshly loaded embedder (cosine ≥ 0.99999 per row).
12. **A real ordinary error isn't a timeout:** feed the session an invalid input through a test hook (wrong dtype). The result is `EmbeddingInferenceError`, not `EmbeddingTimeout`.

## 10. Candidate README policy: designed now, evaluated after 5.4.4, implemented in 5.4.5

### 10.1 Phasing

| Phase | Work |
|---|---|
| **5.4.3b** (this plan) | The design below. **No candidate code; nothing is capped** |
| **After 5.4.4** (labels exist) | Evaluation on the dev split (10.4). You choose the policy |
| **5.4.5** | Implementation of the chosen policy in `/match`, versioned with `matcher_version` |

### 10.2 Principles

- **Skill overlap and recency are never affected.** They keep using every repository's skills and metadata, exactly as today. A budget applies only to the text embedded for the semantic component.
- **Repository metadata is never removed by the README budget.**
  - Every submitted repository contributes a metadata text: name, description, languages and dependencies.
  - It is embedded regardless of the README budget, normally one window, at most 2 for a long dependency list.
  - Metadata windows are **counted separately**, not against the README budget.
  - The total per candidate is therefore README windows (budgeted) plus metadata windows (at most 2 × 30 repositories, given the plan's limit of 30 repositories per request).
- **Truncation is always visible.** The response and stored analyses carry:
  - `candidate_repositories_total`;
  - `candidate_metadata_windows`;
  - `candidate_readme_windows`;
  - `candidate_readme_windows_dropped`;
  - `candidate_repositories_readme_omitted`;
  - `candidate_truncated`.
- **The policy is part of the matcher's identity** and is recorded in `matcher_version`.

### 10.3 Parameters to evaluate (none decided)

| Parameter | Values |
|---|---|
| README window budget per candidate | unbounded, 160, 120, 80 |
| README windows per repository | 16 (no extra cap), 4, 2 |
| Repository order for README text | latest commit first (`latest_commit_at`, else `pushed_at`), ties by name; repositories without a README skipped |

### 10.4 Evaluation method (dev split only; the test split is never used)

1. **Measure real sizes first.** A tokenizer-only tool counts metadata and README windows for every frozen profile.
2. For each policy, rank the frozen corpus with the hybrid engine. Compute NDCG@10, P@10 and label coverage per profile, against "unbounded".
3. Estimate each policy's latency from its total window count (metadata plus README) and the measured per-window cost. Re-measure on the target host before deciding.
4. **Acceptance:**
   - the cheapest policy whose dev NDCG@10 is within **0.01** of unbounded, with no profile dropping more than **0.05**;
   - its p95 total window count fits the latency target on the chosen host.
   - If none qualifies, the target or the host is revisited explicitly; no silent cap.
5. You review the chosen policy and its evidence before 5.4.5 ships.

## 11. Order of work and review gates

**Gate at every stop:**

1. Focused tests for the changed modules.
2. The full backend suite (`pytest`), with counts, failures and skips reported.
3. `ruff check .` and `ruff format --check .`.
4. **Git diff review:** `git status --short` and `git diff --stat` of the step, plus the full diff of every changed file, summarized in the report. `git diff --cached` must be empty.
5. A report of files changed, results, deviations and open decisions; then stop.

**Steps**

1. Interface, `FakeEmbedder`, `embedding_text` (including 4.2), version and hash. → **Gate.**
2. Manifest, loader (2.2), ONNX embedder, factory, `EmbeddingService` (section 9), fetch script, runtime dependency pins. `model`-marked tests run locally against the cached model. → **Gate.**
3. **Requires P1 completed.** Migration 0006, model and repository, `embed-jobs`, `sync --embed`, atomic batches and retry isolation, logging rules. → **Gate**, plus migration DDL and Neon-branch instructions. **Nothing is applied.**
   - *Status Dec 8, 2026:* implemented, hardened after review (per-job windowing isolation, cancellation-safe windowing thread) and tested locally (SQLite, fake and real model). **Source approved by the owner on Dec 8, 2026.** Migration 0006 **not applied** to any Neon database; its PostgreSQL test needs a branch at 0006. Operations: `backend/docs/embeddings.md`.
4. A local `embed-jobs` run on SQLite with synthetic or test data, reporting the window-count distribution and peak RSS. → **Gate** and final review.

## 12. Decision register

| # | Decision | Status / recommendation |
|---|---|---|
| D1 | Checksums committed in the repository (manifest), not a build-time `SHA256SUMS` | Accept |
| D2 | Hugging Face client: **Option A**. Installed normally as a dependency of `tokenizers`; never imported or used during runtime model loading or inference; enforced by the unimportable-module and never-imported tests (2.3) | **Decided: A** |
| D3 | `EMBEDDING_INTRA_OP_THREADS` default 2 until the host is chosen | Accept |
| D4 | Shared lock (`DRSY`, 1) for `sync` and `embed-jobs`; `sync --embed` off by default in 5.4.3b | Accept (restores the approved design) |
| D5 | Inference timeout (10 s web, off for the CLI) with a distinct `EmbeddingTimeout` → 503 `embedding_timeout`; ordinary inference errors as `EmbeddingInferenceError` → 500 `embedding_failed`; caller cancellation re-raises `CancelledError` (section 9.4). The HTTP codes ship in 5.4.5 | Accept |
| D6 | Failed batches retried job by job within a run, and left eligible for later runs | Accept |
| P1 | Prerequisite, not a 5.4.3b decision: the 30 s lock heartbeat as a separate 5.4.1 correction, approved and completed before 5.4.3b step 3 (section 0.1) | **Approved Dec 8, 2026**; all 5 PostgreSQL lock tests passed on a Neon branch |
| D7 | Candidate policy evaluated after 5.4.4 as in section 10; nothing capped in 5.4.3b | Accept |
