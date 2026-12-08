# Database: Neon PostgreSQL, SQLAlchemy async, Alembic

DevReady uses **PostgreSQL on Neon** in production and **SQLite** for automated
tests. The schema is created and changed **only by Alembic migrations**. Never
create tables in the Neon dashboard, and never use `create_all()` against a
real database.

## Connection settings

All values live in `backend/.env` (git-ignored) or the host's environment.
Never commit them, paste them into chat, or print them.

| Variable | Used by | Neon value |
|---|---|---|
| `DATABASE_URL` | the app | **pooled** string (host contains `-pooler`) |
| `DATABASE_URL_UNPOOLED` (alias: `DATABASE_MIGRATION_URL`) | Alembic, `scripts/db_check.py --migration` | **direct** string (no `-pooler`) |
| `DATABASE_URL_POOLED` | nothing (optional place to keep the pooled value) | pooled string |

Paste Neon's strings **as they are** (`postgresql://...?sslmode=require&channel_binding=require`).
`app/core/db_url.py` converts them for asyncpg:

- driver becomes `postgresql+asyncpg`;
- `sslmode` / `sslrootcert` become an explicit `ssl.SSLContext` with
  `CERT_REQUIRED` and hostname checking, trusting certifi's CA bundle
  (`require`, `prefer` and `allow` are upgraded to full verification);
- `channel_binding` is removed: asyncpg does not support it, and certificate plus
  hostname verification is what stops a man in the middle instead;
- prepared-statement caching is disabled and statement names are unique, so the
  app works through Neon's PgBouncer in transaction mode;
- no startup parameters are sent (the pooler rejects unsupported ones);
- a connect timeout (`DATABASE_CONNECT_TIMEOUT_SECONDS`, default 10) covers
  compute cold starts.

Other query parameters are rejected with an error that names them (never the URL).

Pool settings: `DATABASE_POOL_SIZE` (5), `DATABASE_MAX_OVERFLOW` (5),
`DATABASE_POOL_RECYCLE_SECONDS` (300, so idle connections are replaced after
Neon suspends a compute), `DATABASE_ECHO` (false).

## Checking a connection

```powershell
cd backend
python scripts/db_check.py --migration   # direct URL
python scripts/db_check.py               # DATABASE_URL (pooled)
```

Read-only. Prints the target host, TLS version, cipher, the server certificate's
subject and issuer and whether it was verified, the PostgreSQL version, the
Alembic revision, the tables and any schema drift. It never prints the URL or
credentials. Exit code 0 = at head with no drift.

## Case 1: empty Neon database (first deployment)

1. Confirm it is empty: `python scripts/db_check.py --migration` shows
   `alembic revision: none` and `tables (0)`.
2. Optional rehearsal: create a throwaway Neon branch, point
   `DATABASE_URL_UNPOOLED` at it, run `alembic upgrade head`, then
   `alembic downgrade base`, then `alembic upgrade head`, then delete the branch.
3. With `DATABASE_URL_UNPOOLED` set to the production branch's direct URL:
   ```powershell
   alembic upgrade head
   python scripts/db_check.py --migration   # expect the head revision, 12 tables, no drift
   ```
4. Set `DATABASE_URL` to the pooled string and run `python scripts/db_check.py`.
5. Later: `alembic upgrade head` is a deploy step over the direct URL, run once
   per deploy, never on app startup.

## Case 2: existing databases (tables but no Alembic version)

A database built with `Base.metadata.create_all()` (for example an old local
`devready.db`) has tables but no `alembic_version` row. **Do not run
`alembic upgrade head` on it blindly.** Revision `0001` refuses to run when it
finds DevReady tables and points here.

1. Inspect it: `python scripts/db_check.py` lists its tables and revision.
2. Choose one:
   - **Recreate (recommended for local SQLite):** local job data is a cache that
     `POST /api/v1/jobs/sync` can refill. Delete or rename `devready.db`, then
     run `alembic upgrade head`.
   - **Keep the data and baseline it:**
     - Only `job_postings` exists (created before Phase 5.2):
       ```powershell
       alembic stamp 0001_job_postings
       alembic upgrade head
       ```
       `0001` is exactly the pre-5.2 `job_postings` table, and `0002` adds the
       new listing index, so nothing is skipped.
     - All 12 tables exist (created by `create_all()` after Phase 5.2):
       `alembic stamp head`.
3. Verify: `python scripts/db_check.py` must report `no drift`. If it reports
   drift, the database does not match the revision you stamped: fix the
   differences or recreate it. Never stamp a database you have not inspected.

`alembic stamp` only writes the version row; it runs no DDL.

## Migrations

| Revision | Creates |
|---|---|
| `0001_job_postings` | `job_postings` (unchanged from before 5.2) |
| `0002_skills_taxonomy` | `skills`, `skill_aliases`, `job_skills`, index `ix_job_postings_active_last_seen` |
| `0003_profiles_and_snapshots` | `developer_profiles`, `profile_snapshots`, `repositories`, `repository_snapshots` |
| `0004_analysis` | `analysis_runs`, `analysis_run_skills`, `developer_skills`, `job_matches` |
| `0005_job_normalization_metadata` | Columns only: `job_postings.normalization_version`, `taxonomy_version`, `normalized_at`, `provider_remote`, index `ix_job_postings_versions`, check `ck_job_postings_normalization_version_non_negative`; `job_matches.job_content_hash` |
| `0006_job_embeddings` | `job_embeddings` (one aggregated MiniLM vector per job and `embedding_version`; FK to `job_postings` ON DELETE CASCADE; CHECKs on `dim`, `window_count`, `token_count`, `length(vector) = dim * 4`; unique (`job_id`, `embedding_version`); index (`embedding_version`, `updated_at`)) |

`developer_skills` is in `0004` because it references `analysis_runs`.

## Testing 0005 on a Neon branch (not applied yet)

`0005` is reviewed on a throwaway branch first. Main Neon is not touched.

1. In the Neon console, create a branch from main, e.g. `test-0005-<date>`.
   Copy its **direct** connection string (host without `-pooler`). The Connect
   dialog shows the pooled string by default: turn off "Connection pooling"
   first. With a pooled URL the advisory-lock tests fail with a
   `ConfigurationError`, and Alembic only warns.
2. In a new PowerShell window, point every URL at the branch. Shell variables
   override `backend/.env`, which holds the main database's URLs:
   ```powershell
   cd backend
   $env:DATABASE_URL_UNPOOLED = "<branch direct URL>"
   $env:DATABASE_MIGRATION_URL = $env:DATABASE_URL_UNPOOLED
   $env:DATABASE_URL = $env:DATABASE_URL_UNPOOLED
   $env:DEVREADY_TEST_POSTGRES_URL = $env:DATABASE_URL_UNPOOLED
   ```
3. Check the target before changing anything. The host printed must be the
   branch's endpoint, and the revision `0004_analysis`:
   ```powershell
   .venv\Scripts\python.exe scripts\db_check.py --migration
   ```
4. Upgrade, check, downgrade, upgrade again:
   ```powershell
   .venv\Scripts\alembic.exe upgrade head
   .venv\Scripts\python.exe scripts\db_check.py --migration   # 0005, no drift
   .venv\Scripts\alembic.exe downgrade 0004_analysis
   .venv\Scripts\python.exe scripts\db_check.py --migration   # 0004, drift = the 5 new columns
   .venv\Scripts\alembic.exe upgrade head
   ```
5. Check that existing rows were not changed: the job count is the same as
   before, and every existing job has `normalization_version = 0` and
   `taxonomy_version`, `normalized_at`, `provider_remote` NULL.
6. Run the PostgreSQL tests: `.venv\Scripts\python.exe -m pytest -m postgres`.
7. Close the window (the variables go with it) and delete the branch.

Locks: on about 6,000 jobs, the `ADD COLUMN`s, the `CREATE INDEX` and the
`CHECK` should take under a second (not measured), but they briefly block writes to
`job_postings`. Do not run it during a sync.

## Testing 0006 on a Neon branch (not applied yet)

`0006` creates one new, empty table and changes no existing data. It needs
`0005` first. Test it like `0005`, on a throwaway branch only:

1. Create a branch from main and copy its **direct** connection string
   (Connection pooling off). In a new PowerShell window in `backend`, point
   `DATABASE_URL_UNPOOLED`, `DATABASE_MIGRATION_URL`, `DATABASE_URL` and
   `DEVREADY_TEST_POSTGRES_URL` at it (as for `0005`).
2. `.venv\Scripts\python.exe scripts\db_check.py --migration`: the host must be
   the branch's, without `-pooler`.
3. Upgrade, check, downgrade, upgrade again:
   ```powershell
   .venv\Scripts\alembic.exe upgrade head
   .venv\Scripts\python.exe scripts\db_check.py --migration   # 0006_job_embeddings, 13 tables
   .venv\Scripts\alembic.exe downgrade 0005_job_normalization_metadata
   .venv\Scripts\alembic.exe upgrade head
   ```
4. Run the PostgreSQL tests:
   `.venv\Scripts\python.exe -m pytest -m postgres -v`. This now includes
   `test_postgres_embeddings.py`, which checks the CHECKs, the unique key and
   the cascade inside a transaction it rolls back. It writes nothing that stays.
5. Close the window and delete the branch.

`db_check` also reports Neon's sample table `playing_with_neon` as drift if it
exists; that is not DevReady's.

Every revision has a full downgrade. On production, prefer a forward fix over a
downgrade: downgrading `0003`/`0004` drops profile and analysis history.

Writing a new migration: change the models, then
`alembic revision -m "describe change"` and write `upgrade()`/`downgrade()`
explicitly (autogenerate against a scratch SQLite or Neon branch can draft it).
`tests/integration/test_migrations.py` fails if models and migrations drift.

## Job sync lock

Only one job sync runs at a time, across the CLI, the HTTP endpoint and the
scheduler. On PostgreSQL this is a session-level advisory lock,
`pg_try_advisory_lock(0x44525359, 1)`, held on one dedicated connection to the
**direct** URL (`DATABASE_URL_UNPOOLED`); pooled hosts are refused.

While the lock is held, that connection checks every
`JOB_SYNC_LOCK_HEARTBEAT_SECONDS` (default 30) that its session still holds the
lock (`pg_locks`, 10 s timeout). If the check fails, times out or finds the lock
gone, the lock is presumed lost: the sync stops before its next page with a
`LockLost` error, reports `lock_lost: true` and `partial_failure`, and the CLI
exits with 1. Expiry still runs. A lost lock means another sync may already be
running; writes are idempotent, so no data is at risk.

## Tests

Tests never connect to Neon. They build throwaway SQLite files by running the
real migrations, render the PostgreSQL DDL offline (`alembic upgrade head --sql`),
and prove TLS verification against local test certificates
(`tests/integration/test_tls_verification.py`, needs the `cryptography` dev
dependency; the asyncpg cases run only where asyncpg is installed).

## Troubleshooting

- **`prepared statement "__asyncpg_stmt_..." already exists`**: the URL did not go
  through `build_engine_config`; always create engines with `create_db_engine`.
- **Warning "migration URL points at a connection pooler"**: set
  `DATABASE_URL_UNPOOLED` to the direct string.
- **`SSLCertVerificationError`**: the server certificate did not verify against
  certifi's bundle (or `sslrootcert`), or the hostname did not match. Do not
  switch to `sslmode=disable`; check the hostname in the URL.
- **Timeouts on the first request after idle**: the Neon compute was waking up;
  raise `DATABASE_CONNECT_TIMEOUT_SECONDS` if needed.
