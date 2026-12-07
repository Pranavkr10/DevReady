# Arbeitnow feed: measured behaviour (step 5.4.0b)

Status: **days 1–3 observed; awaiting owner review of the provisional decisions** (Dec 5, 6 and 7, 2026). All numbers come from read-only GET requests to `https://www.arbeitnow.com/api/job-board-api`. No database was touched.

## Observations

| Run | Time (UTC) | Spacing | Pages fetched | Ended by | Items | Unique slugs |
|---|---|---|---|---|---|---|
| Fast pass A (pre-plan investigation) | 2026-12-05 ≈03:33 | 1.5 s | 20 | HTTP 429 on page 21 | 5,205 | 5,128 |
| Fast pass B (5 s after A) | ≈03:35 | 1.5 s | 5 | HTTP 429 on page 6 | 1,500 | 1,463 |
| **Day 1 slow probe** | 03:54–04:01 | 15 s | **28** | **feed end** (`links.next` = null) | 6,153 | **5,999** |
| Page 29 check | 04:02 | single request | 1 | — | 0 | — |
| **Day 2 slow probe** | 2026-12-06 12:26–12:33 | 15 s | **29** | **feed end** (`links.next` = null) | 6,384 | **6,380** |
| **Day 3 slow probe** | 2026-12-07 06:13–06:20 | 15 s | **28** | **feed end** (`links.next` = null) | 5,517 | **5,516** |

The day 1 report is in `.feed-probes/day1-2026-12-05.json`, which is gitignored and contains slugs and timestamps only, no job text. It was produced by `python scripts/probe_arbeitnow_feed.py probe --out .feed-probes/day1-2026-12-05.json`.

## Answers

### 1. How many pages are there?

**28 pages on Dec 5, 2026, at 03:54 UTC**, holding 6,153 items and **5,999 unique jobs**.

| Pages | Items per page |
|---|---|
| 1–10 | 300 each |
| 11 | 280 |
| 12–13 | 250 each |
| 14–22 | 200 each |
| 23–28 | 164, 150, 133, 50, 50, 26 |

`meta.per_page` always equals the number of items actually returned. It is not a fixed page size, so the feed's size cannot be computed from page 1.

### 2. Does `has_next` reliably indicate more pages?

**Yes, in every observation so far.**

- `links.next` was present on pages 1–27 and null on page 28.
- Page 29 returned HTTP 200 with an empty `data` list, `links.next = null`, `per_page = 0`, and `links.prev` pointing to page 28. The end is therefore marked consistently.
- No run has seen `has_next` stop early, before the real end, or keep pointing past it. Days 2 and 3 will check this again.
- An empty page combined with `has_next` set would mean a broken loop. The sync should still stop if a page returns 0 items, whatever `has_next` says.

`meta` must not be used for pagination:

- `meta.from` advances by 100 per page while pages hold up to 300 items.
- `meta.from` is null on pages 26–28.
- `meta.to` always equals the item count.

### 3. Do page counts change during the observation period?

**Page composition changes within minutes. The total page count has one observation so far.**

- Between pass A (≈03:33) and day 1 (03:54), the sizes of pages 11–13 changed from 300 / 257 / 248 to 280 / 250 / 250.
- Pages 1–20 held 5,205 items (5,128 unique) in pass A and 5,180 items (5,098 unique) in day 1.
- The feed is not a stable list: pages are rebuilt as jobs are added and removed. `meta.info` says the feed is updated hourly.
- Whether the total page count (28) drifts from day to day is what days 2 and 3 measure.

**The feed is not ordered by `created_at`**, despite `meta.info` ("ordered by the `created_at` timestamp"). Within each page, and across pages, `created_at` is out of order. For example:

- page 1 spans Dec 3 16:01 to Dec 5 01:17;
- page 9 spans Nov 28 03:07 to Dec 4 19:32;
- page 28 spans Nov 28 03:43 to Dec 2 12:32.

Jobs on later pages are therefore **not** necessarily older.

### 4. Do duplicate jobs appear across pages?

**Yes: 154 slugs (≈2.5 %) appeared twice in the day 1 run, always on two adjacent pages.** No slug appeared on non-adjacent pages, and none appeared twice within one page.

The duplication looks structural, not caused by drift during the run. In pages 1–20, pass A (≈30 s long) had 77 repeats and day 1 (≈5 min) had 82. A run five times longer produced almost the same number.

Consequences:

- A sync must de-duplicate by `(source, external_id)` across the whole run, which plan step 5.4.1 adds.
- Counts such as "jobs fetched" must be reported as unique jobs. Today a repeat on the next page updates the same row a second time and is counted twice.

### 5. Is the proposed 20-page safety cap sufficient?

**No.**

- Pages 1–20 hold 5,098 of the 5,999 unique jobs (85 %). The 901 jobs only on pages 21–28 would never be refreshed.
- They would expire 30 days after they were last seen, even while still listed.
- Because the feed is not ordered by date (answer 3), the dropped jobs are an arbitrary 15 %, not the oldest ones.
- The approved claim "DevReady mirrors the newest ~5,000 jobs" (Q3) is therefore inaccurate.

**Recommendation** (now provisionally approved; see "Decisions" below):

| Setting | Approved | Recommended | Why |
|---|---|---|---|
| `JOB_SYNC_MAX_PAGES` | 20 | **35** | Covers the observed 28 pages with 25 % headroom. It remains a safety cap and still reports `cap_reached` |
| `JOB_SYNC_PAGE_DELAY_SECONDS` | 2.0 | **15** | The only spacing observed to complete a full run without a 429 (answer 6) |
| Cron interval | 6 h | 6 h | Unchanged. A full run takes ≈ 7–9 min and ≈ 46 MB |

At 15 s spacing a full sync takes about 7 minutes. That is too long for an HTTP request (risk R4), so the cron job (`python -m app.cli sync`) is the only scheduled path. The manual `POST /api/v1/jobs/sync` should get a lower page limit, or run in the background, in step 5.4.1.

### 6. What happens on errors and rate limits?

**Observed:**

| Situation | Provider behaviour |
|---|---|
| Fast requests (1.5 s apart) | **HTTP 429 after about 20 requests.** A second burst 5 s later got a 429 after 5 requests, so the limit did not reset within seconds |
| Slow requests (15 s apart) | 28 + 1 requests, no 429 |
| Rate-limit headers | Every 200 response carried `X-RateLimit-Limit: 50` and `X-RateLimit-Remaining: 49` (48 once). Remaining went back to 49 between requests 15 s apart, so the advertised window is short |
| 429 response | **No `Retry-After` header** |
| Page size | 1.3–2.9 MB per page, ≈ 46 MB for a full run; each response arrived in well under the client's 15 s timeout |

The 429s after ~20 fast requests do not fit the advertised limit of 50. There may be a second limiter, for example on bytes or bursts. The exact window is unknown and is not needed: a 15 s spacing avoids it.

**Not observed:** HTTP 5xx, timeouts, or malformed JSON. These are handled by design, not from evidence.

**Current DevReady behaviour** (`app/clients/job_api_client.py`, `app/services/job_ingestor.py`):

- There are no retries. A 429 raises `APIRateLimitError` with `retry_after=None`, and other non-2xx responses raise `ExternalAPIError`.
- A failure on page 1 returns HTTP 502 to the caller with nothing written.
- A failure on a later page keeps the committed pages, records the error, still runs expiry, and returns `partial_failure = true`.
- Any other exception, for example from the database, aborts the run and skips expiry (finding C4).

**Planned behaviour** (plan section 2.3, step 5.4.1):

- A 429 stops the run at once, sets `rate_limited` and `truncated`, still runs expiry, and returns a partial result. There is no automatic retry, because the provider gives no `Retry-After`.
- 5xx responses, timeouts and invalid JSON are recorded the same way, as `partial_failure`.
- An empty page stops the run whatever `has_next` says.

## Day 2 results (Dec 6, 2026)

One slow probe at 15 s spacing, started 12:26:07 UTC, about 32.5 hours after day 1. Report: `.feed-probes/day2-2026-12-06.json` (gitignored, slugs and timestamps only). No extra requests were made; unlike day 1, there was no separate check of the page after the last one.

### Size

| | Day 1 | Day 2 |
|---|---|---|
| Pages | 28 | **29** |
| Items | 6,153 | 6,384 |
| Unique jobs | 5,999 | **6,380** (+381, +6.4 %) |
| Bytes | ≈ 46.0 MB | ≈ 47.8 MB |
| Duration | ≈ 7 min | ≈ 7.2 min |

Day 2 page sizes:

| Pages | Items per page |
|---|---|
| 1–10 | 300 each |
| 11 | 299 |
| 12–13 | 250 each |
| 14 | 201 |
| 15–22 | 200 each |
| 23–29 | 163, 150, 150, 150, 80, 50, 41 |

The page count grew by one in a day. The shape of the feed (300 / 250 / 200 / 150 / small tail) is the same as day 1.

### End of feed

- `links.next` was present on pages 1–28 and null on page 29, the last non-empty page (41 items).
- `has_next` again ended exactly at the real end. No page came back empty.

### Cross-page duplicates

**4 repeated slugs, all on adjacent pages (gap 1).** Day 1 had 154, also all on adjacent pages. No slug appeared on non-adjacent pages.

This is a large drop. Day 1 suggested the repeats were structural, because a 30 s run and a 5 min run had almost the same count. Day 2 shows the count varies a lot between days. The cause is not known from this data.

### Movement between days (`compare`)

| | Count |
|---|---|
| Jobs in both days | 5,544 |
| Only in day 1 (disappeared) | 455 (7.6 % of day 1) |
| Only in day 2 (new) | 836 (13.1 % of day 2) |

Page shift of shared jobs (day 2 page minus day 1 page; positive means a later page):

| Shift | −1 | 0 | +1 | +2 | +3 | +4 | +5 | +6 |
|---|---|---|---|---|---|---|---|---|
| Jobs | 3 | 574 | 1,509 | 715 | 1,610 | 257 | 768 | 108 |

- Median shift: **+2 pages**. Maximum: **+6 pages**.
- Only 574 shared jobs (10 %) stayed on the same page. Almost all others moved later, as new jobs were added ahead of them.
- All 836 new jobs were within the first 28 pages of day 2, so new jobs are not only appended at the end.

### Rate limits and errors

- 29 requests, all HTTP 200. **No 429, no errors, no timeouts.**
- Every response carried `X-RateLimit-Limit: 50` and `X-RateLimit-Remaining: 49` (48 once, on page 6), the same as day 1.
- No `Retry-After` header was seen (none is expected on a 200).

### Against the provisional decisions

- **Cap 35:** the feed ended at 29 pages, 6 below the cap. Headroom fell from 7 pages to 6 in one day. One more day is needed before calling this a trend.
- **15 s spacing:** a second full run completed without a 429.
- **`links.next` as end signal:** held again.
- **Run-level de-duplication:** still needed (4 repeats), but repeats were far fewer than on day 1.
- `meta` was again inconsistent (`meta.from` null on pages 28–29), and `created_at` was again out of order within and across pages.

## Day 3 results (Dec 7, 2026)

One slow probe at 15 s spacing, started 06:13:37 UTC. Report: `.feed-probes/day3-2026-12-07.json` (gitignored, slugs and timestamps only). It ran about 17.8 hours after day 2, not the planned 24 h, because of when the scheduled task fired. No extra requests were made and there was no separate check of the page after the last one.

### Size

| | Day 2 | Day 3 |
|---|---|---|
| Pages | 29 | **28** |
| Items | 6,384 | 5,517 |
| Unique jobs | 6,380 | **5,516** (−864, −13.5 %) |
| Bytes | ≈ 47.8 MB | ≈ 44.2 MB |
| Duration | ≈ 7.2 min | ≈ 7.0 min |

Day 3 page sizes:

| Pages | Items per page |
|---|---|
| 1–6 | 300 each |
| 7 | 261 |
| 8–12 | 250 each |
| 13 | 243 |
| 14–20 | 200 each |
| 21–28 | 198, 83, 50, 50, 50, 50, 50, 32 |

The feed shrank by one page and 864 jobs. The shape also changed: only 6 pages held 300 items (10 on days 1 and 2), and the tail had five pages of exactly 50. Page sizes cannot be used to predict the feed's size.

### End of feed

- `links.next` was present on pages 1–27 and null on page 28, the last non-empty page (32 items).
- `has_next` again ended exactly at the real end. No page came back empty.

### Cross-page duplicates

**1 repeated slug, on adjacent pages (gap 1).** Day 1 had 154 and day 2 had 4. No slug appeared on non-adjacent pages.

### Movement since day 2 (`compare`)

| | Count |
|---|---|
| Jobs in both days | 5,095 |
| Only in day 2 (disappeared) | 1,285 (20.1 % of day 2) |
| Only in day 3 (new) | 421 (7.6 % of day 3) |

Page shift of shared jobs (day 3 page minus day 2 page):

| Shift | −5 | −4 | −3 | −2 | −1 | 0 | +1 | +2 | +3 |
|---|---|---|---|---|---|---|---|---|---|
| Jobs | 12 | 51 | 60 | 98 | 13 | 770 | 2,192 | 1,072 | 827 |

- Median shift: **+1 page**. Maximum: **+3 pages**; largest backward move: **−5 pages**.
- 419 of the 421 new jobs were on pages 1–3; the other 2 were on page 20. On day 2, new jobs were spread over the first 28 pages.
- The 1,285 disappeared jobs came from day-2 pages 4–29, not only from the tail. 39 of them were on day-2 page 29, which no longer exists.

### Movement since day 1 (`compare`)

| | Count |
|---|---|
| Jobs in both days | 4,299 |
| Only in day 1 (disappeared) | 1,700 (28.3 % of day 1) |
| Only in day 3 (new) | 1,217 (22.1 % of day 3) |

- Median shift: **+5 pages**. Maximum: **+7 pages**; largest backward move: **−4 pages**.
- 4,297 jobs were in all three runs.
- 2 jobs were in day 1, absent on day 2, and back on day 3.

### Rate limits and errors

- 28 requests, all HTTP 200. **No 429, no errors, no timeouts.**
- Every response carried `X-RateLimit-Limit: 50` and `X-RateLimit-Remaining: 49`.
- No `Retry-After` header was seen (none is expected on a 200).
- `meta` was again inconsistent (`meta.from` null on pages 23–28), and `created_at` was again out of order across pages.

## Three-day comparison

| | Day 1 (Dec 5) | Day 2 (Dec 6) | Day 3 (Dec 7) |
|---|---|---|---|
| Pages | 28 | 29 | 28 |
| Unique jobs | 5,999 | 6,380 | 5,516 |
| Cross-page duplicates | 154 | 4 | 1 |
| `links.next` ended at last non-empty page | yes | yes | yes |
| Max page shift vs previous day | — | +6 | +3 (−5 backward) |
| Jobs new since previous day | — | 836 | 421 |
| Jobs gone since previous day | — | 455 | 1,285 |
| 429 seen | no | no | no |

Against the provisional decisions (the decisions themselves are unchanged):

- **Cap 35:** supported. The largest feed was 29 pages, 6 below the cap; day 3 was 28.
- **15 s spacing:** supported. 3 full runs, 85 requests, 0 × 429.
- **Stop on null `next` or empty page:** supported for null `next` (3 of 3 runs ended at the last non-empty page). The empty-page branch was seen only once, in the day-1 check of page 29.
- **Run-level de-duplication:** supported. Repeats appeared in every run (154, 4, 1), always on adjacent pages.
- **6-hour interval:** not tested. Runs were daily; daily churn was up to 1,285 jobs gone and 836 new.
- **Recovery of missed jobs within the 30-day expiry:** not tested. The window was 2 days. 2 jobs absent on day 2 came back on day 3, which fits the design but proves nothing about 30 days.

## Manual endpoint request time (step 5.4.1)

`POST /api/v1/jobs/sync` runs inside the HTTP request and is limited to `JOB_SYNC_MANUAL_MAX_PAGES = 3`.

| Part | Time | Source |
|---|---|---|
| 2 sleeps between 3 pages | 30 s | `JOB_SYNC_PAGE_DELAY_SECONDS = 15` |
| 3 page requests | ≈ 1.5 s (≈ 0.5 s each) | day 3 probe timings; the client times out after 15 s per request |
| Normalizing and writing up to ≈ 900 jobs | not measured | — |
| **Total** | **at least ≈ 31.5 s**, plus the database writes | |

- In the worst case each request can take up to 15 s before timing out, so the fetch part can reach about 75 s.
- The frontend does not call this endpoint; only an operator does.
- **No deployment platform has been chosen.** Before one is chosen, check its HTTP request timeout, and its proxy's, against about 75 s plus the write time. If a platform cannot hold the request that long, lower the manual page limit or run the manual sync in the background. That choice is the owner's, not this step's.

## Decisions (provisional, Dec 5, 2026)

These were approved on day-1 evidence. **They are not implemented until days 2 and 3 have been observed and reviewed.**

**Pagination**
- `JOB_SYNC_MAX_PAGES = 35`.
- Follow `links.next` only, never `meta.from`, `meta.to` or `meta.per_page`.
- Stop when `next` is null or a page comes back empty.
- De-duplicate across the whole run by `(source, external_id)`.
- Report raw items fetched and unique jobs as separate counts.
- Report `cap_reached` when the cap is hit while another page exists.

**Rate limiting**
- `JOB_SYNC_PAGE_DELAY_SECONDS = 15`.
- No automatic retry after a 429 unless the provider supplies `Retry-After`.
- Record rate-limited and partial outcomes explicitly.

**Scheduling**
- The interval stays at 6 hours.
- Full ingestion runs only through the CLI/cron path, never inside a long HTTP request.
- The manual `POST /api/v1/jobs/sync` is limited to 3 pages.
- The in-process scheduler stays off on production web instances.

**Mutable feed**
- The feed changes while it is read and is never treated as a consistent snapshot.
- Repeated jobs are de-duplicated.
- Incomplete and partial runs are reported as such, and no output claims a complete mirror.
- A job missed by one run (moved across a page boundary) is refreshed by a later run. Expiry needs 30 days without being seen, about 120 consecutive runs. Each run reports `not_seen_this_run`.

**Advisory lock**
- A dedicated connection to the direct, unpooled PostgreSQL URL.
- A session-level lock held for the whole sync.
- The lock is released safely on success, failure and cancellation.

The implementation design is in section 2.3 of the Phase 5.4 revised plan.

## Terms of use

From `meta.terms`:

- It is a free public API, and the provider asks users not to abuse it.
- A link back to Arbeitnow is appreciated.
- Commercial users should contact Arbeitnow and propose a monthly fee.

**Decision Q1 (Dec 5, 2026):** DevReady is non-commercial, a portfolio and learning project with no charges or ads. The UI will show an Arbeitnow attribution link. Contact Arbeitnow before any paid use.

## Remaining observations (days 2 and 3)

Run once per day, at least 24 h apart, never more than once a day:

```powershell
cd backend
.venv\Scripts\python.exe scripts\probe_arbeitnow_feed.py probe --out .feed-probes\day2-2026-12-06.json
.venv\Scripts\python.exe scripts\probe_arbeitnow_feed.py compare .feed-probes\day1-2026-12-05.json .feed-probes\day2-2026-12-06.json
```

Each run should record:

- the total page count and unique jobs;
- whether `has_next` ended exactly at the last non-empty page;
- the number of cross-page repeats;
- the jobs that appeared or disappeared since the previous day, and how far shared jobs moved between pages (from the `compare` command).

All three runs are now done (see "Three-day comparison"). After each run, update this document. Once day 3 is in, the decisions above are reviewed and either confirmed or adjusted before step 5.4.1 implements them.
