# DevReady — P1: advisory-lock heartbeat (a correction to Phase 5.4.1)

Status: **approved Dec 7, 2026 with the recommended decisions (D1 `pg_locks` check, D2 additive `lock_lost`, D3 expiry runs, D4 both check points, D5 30 s / 10 s). Implemented; gate passed. The PostgreSQL tests 12-13 await a run on a Neon branch. One addition beyond the plan: a `LockLost` error never makes the HTTP endpoint return 502 (it is not an upstream failure).** Prerequisite P1 of the Phase 5.4.3b plan (section 0.1): it must be approved and completed before 5.4.3b step 3, which puts embedding under the shared sync lock. It is its own task, with its own review gate.

## 1. The gap

The approved lock design (Phase 5.4 architecture plan, section 2.7) includes a heartbeat. In summary:

| Aspect | Approved specification |
|---|---|
| Heartbeat | Every 30 s, `SELECT 1` on the lock connection. On failure the lock is presumed lost: the sync task is stopped before its next page, and the run reports `lock_lost` |

The 5.4.1 implementation (`app/services/sync_lock.py`, committed in `690a33f`) takes and releases the lock correctly but has **no heartbeat**:

- `advisory_lock()` yields nothing;
- `locked_sync()` and `JobIngestor.sync_jobs()` never learn whether the lock is still held.

**Why it matters.** A session-level advisory lock lasts exactly as long as its connection's server session. If that connection drops silently, through a network cut, a Neon compute restart or an idle timeout, the server releases the lock. A second sync can then take it while the first is still writing. Today a manual sync lasts at most ~45 s and a full sync ~7 min. With embedding (5.4.3b step 3), one lock hold can last many minutes. Writes are idempotent upserts, so data is not at risk, but **exclusivity** is.

## 2. Design

### 2.1 `LockHandle`

`job_sync_lock()` and `advisory_lock()` yield a `LockHandle` instead of `None`:

```python
class LockHandle:
    @property
    def lost(self) -> bool: ...      # True once the lock is presumed lost; never reset
    lost_reason: str | None          # "heartbeat_failed" | "heartbeat_timeout" | "not_held"
```

- **The in-process (SQLite) lock** yields a handle whose `lost` is always `False`: it cannot be lost.
- **Callers that ignore the handle keep working.** Existing test lock factories that yield `None` are treated as "never lost".

### 2.2 The heartbeat task (PostgreSQL only)

- **Start:** started by `advisory_lock()` right after `pg_try_advisory_lock` succeeds. It runs on the **same** dedicated lock connection; no new connection.
- **Loop, until stopped:**
  1. Wait `JOB_SYNC_LOCK_HEARTBEAT_SECONDS` (default **30**), or until told to stop.
  2. Run the check query with a **10 s** timeout (the existing `LOCK_COMMAND_TIMEOUT_SECONDS`).
  3. On an exception or a timeout, mark the handle lost (`heartbeat_failed` / `heartbeat_timeout`), log one WARNING (event `job_sync_lock_lost`, no URL or credentials), and stop the loop. If the query says the lock isn't held, mark it lost as `not_held`.
- **Check query (decision P1-D1):**
  - **approved:** `SELECT 1`, which proves the session is alive, and so the session-level lock with it;
  - **recommended:** `SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND classid = $1 AND objid = $2 AND objsubid = 2 AND granted)`, which also proves this session still holds **this** lock. It costs about the same, one round trip on a tiny catalog view.
- **No overlapping operations on the connection.** asyncpg allows one operation at a time per connection. On release, the wrapper:
  - sets the stop signal;
  - **waits for an in-flight heartbeat query to finish** (bounded by its 10 s timeout) instead of cancelling it mid-query;
  - only then runs `pg_advisory_unlock` and closes the connection, as today.
  - If that wait itself is cancelled (Ctrl-C), the existing cleanup applies: the connection is closed or terminated, which releases the lock on the server, and `CancelledError` is re-raised.

### 2.3 Stopping the run

The approved spec says the sync "is stopped before its next page". P1 implements this cooperatively, never by cancelling the task mid-transaction.

- **The handle is passed down:** `locked_sync()` passes it to `run`, and `JobIngestor.sync_jobs(..., lock=handle)` receives it.
- **Check points (decision P1-D4):** `handle.lost` is checked
  1. before each page fetch (after the inter-page sleep);
  2. before each page write.
- **When the lock is lost at a check point:** the run stops there. It records `SyncError(page, "LockLost", "the sync lock was lost (<reason>)")` and sets `partial_failure = True`, `truncated = True` and `lock_lost = True`.
- **Expiry still runs (decision P1-D3).** `mark_expired_postings` only marks rows past their 30-day `expires_at`. It is idempotent and safe even if another sync runs at the same time. This keeps the 5.4.1 rule that expiry runs after every run that started, except on cancellation.
- **Embedding (5.4.3b step 3)** checks the same handle before each embedding batch. That code is not part of P1.

**Detection time:** a lost lock is noticed within at most `30 + 10` s, and the run stops at the next check point: at most one page fetch (≤ 15 s spacing plus the request), or one page write.

### 2.4 Reporting (decision P1-D2)

- **Recommended (additive):** a new boolean `lock_lost` in `JobSyncResult`, in the JSON sync summary and in `JobSyncResponse`. The outcome is `partial_failure`, and the error list contains `LockLost`.
  - Adding a field to the API response is backward compatible.
  - CLI exit code 1 (partial), as for other partial failures.
- **Alternative (no contract change):** report it only as a `LockLost` entry in `errors`, with outcome `partial_failure`.

### 2.5 Settings

| Setting | Default | Notes |
|---|---|---|
| `JOB_SYNC_LOCK_HEARTBEAT_SECONDS` | 30 | `ge=1`; tests use small values. Not asserted in tests |

The heartbeat query timeout reuses `LOCK_COMMAND_TIMEOUT_SECONDS` (10 s).

## 3. Files

| File | Change |
|---|---|
| `app/services/sync_lock.py` | `LockHandle`; heartbeat task in `advisory_lock`; release waits for an in-flight heartbeat; in-process lock yields a never-lost handle |
| `app/services/job_sync.py` | `locked_sync` passes the handle to `run`; summary includes `lock_lost` |
| `app/services/job_ingestor.py` | `sync_jobs(..., lock=None)`; the two check points; `LockLost` error; `lock_lost` in `JobSyncResult` |
| `app/api/v1/jobs.py`, `app/schemas/jobs.py` | `lock_lost` in `JobSyncResponse` (if D2 = additive) |
| `app/cli.py` | No change expected (partial → exit 1 already) |
| `app/core/config.py` | `JOB_SYNC_LOCK_HEARTBEAT_SECONDS` |
| `docs/database.md` | One paragraph on the heartbeat and `lock_lost` |
| Tests | Section 4 |

No migration, no Neon operation, no dependency change.

## 4. Tests

**Unit (fake lock connection; default run).** The fake records every call with timestamps, **fails the test on overlapping operations**, and can be told to raise, hang, or report the lock as not held.

1. **Heartbeat runs:** with a 0.05 s interval, the check query runs repeatedly while the lock is held, and stops after release.
2. **Failure marks the lock lost:** a raising heartbeat sets `lost` (`heartbeat_failed`) and logs one `job_sync_lock_lost` WARNING without the URL. The loop stops.
3. **A hanging heartbeat times out:** a query that never returns is cut at the timeout and gives `heartbeat_timeout` (a test-sized timeout).
4. **`not_held`:** with the recommended P1-D1 query, a result of `False` marks the lock lost.
5. **Release never overlaps a heartbeat:** a release requested while a heartbeat query is in flight runs unlock only after that query returns. The fake would fail on overlap.
6. **Cancellation:** a holder cancelled while a heartbeat is in flight still closes or terminates the connection and re-raises `CancelledError`.
7. **In-process lock:** the handle is never lost.

**Ingestor and entry points (SQLite).**

8. **Lost before a fetch:** a handle marked lost during page 1's write makes the run stop before fetching page 2. It reports `LockLost`, `partial_failure`, `truncated` and `lock_lost`, still runs expiry, and keeps page 1.
9. **Lost before a write:** a handle marked lost during a page fetch means that page is not written.
10. **Summary and response:** the JSON summary and the HTTP 200 body include `lock_lost: true`, and the CLI exits with 1.
11. **Healthy runs are unchanged:** `lock_lost` is false and every existing sync test passes unchanged, apart from the added field.

**PostgreSQL integration** (marker `postgres`, opt-in; you run it on a Neon branch or a local PostgreSQL):

12. Take the lock, then from a second connection `pg_terminate_backend()` the lock session (found by `application_name = devready-sync-lock`). Expected:
    - the handle is lost within the heartbeat interval plus the timeout (test-sized);
    - a second `job_sync_lock` can now be acquired, which shows why stopping matters;
    - the first holder's release completes without raising.
13. The heartbeat query works against real PostgreSQL. With D1 = `pg_locks`, it returns `True` while held.

## 5. Order and gate

1. Lock handle and heartbeat (`sync_lock.py`), with tests 1–7, 12 and 13.
2. Ingestor, summary and response, with tests 8–11.
3. **Gate:** focused tests, the full suite, `ruff check .` and `ruff format --check .`, and a Git diff review with `git diff --cached` empty. Then stop.

The PostgreSQL tests (12–13) are skipped locally and are for you to run on a Neon branch with `DEVREADY_TEST_POSTGRES_URL`, as before. Nothing touches main Neon.

## 6. Decisions

| # | Decision | Recommendation |
|---|---|---|
| P1-D1 | Heartbeat query: approved `SELECT 1`, or the `pg_locks` ownership check | **`pg_locks` check**: same cost, and it proves this session still holds this lock, not just that the connection is up |
| P1-D2 | Reporting: additive `lock_lost` field in the result, summary and API response, or a `LockLost` error entry only | **Additive field**, plus the error entry |
| P1-D3 | Run expiry after a lost lock | **Yes**: idempotent, threshold-based, and consistent with the 5.4.1 rule |
| P1-D4 | Check points: before each page fetch and before each page write | **Both** |
| P1-D5 | Interval 30 s (configurable), query timeout 10 s | Accept (as approved) |
