# DevReady

**Evidence-based developer readiness and job matching, powered by
GitHub.**

DevReady analyses a developer's public GitHub profile, identifies skills
demonstrated in real repositories, and ranks stored job postings by how
closely they match that evidence. Every recommendation is explainable:
users can inspect matched skills, missing skills, and the repository
evidence behind the profile.

```{=html}
<p align="center">
```
`<a href="https://devready-29xc.onrender.com">`{=html}`<strong>`{=html}🚀
Try DevReady`</strong>`{=html}`</a>`{=html}   ·  
`<a href="https://github.com/Pranavkr10/DevReady">`{=html}Source
code`</a>`{=html}   ·  
`<a href="https://devready-api.onrender.com/docs">`{=html}API
documentation`</a>`{=html}
```{=html}
</p>
```

------------------------------------------------------------------------

## Table of contents

-   [Why DevReady?](#why-devready)
-   [How it works](#how-it-works)
-   [Features](#features)
-   [Matching and scoring](#matching-and-scoring)
-   [Technology stack](#technology-stack)
-   [Architecture](#architecture)
-   [API overview](#api-overview)
-   [Run locally](#run-locally)
-   [Environment variables](#environment-variables)
-   [Testing](#testing)
-   [Current limitations and roadmap](#current-limitations-and-roadmap)
-   [Deployment](#deployment)
-   [Project documentation](#project-documentation)

## Why DevReady?

Most job-matching systems depend heavily on skills that candidates
manually enter into a profile or resume. Those claims can be incomplete,
outdated, or difficult to verify.

A developer's GitHub profile contains another source of information:
programming-language usage, dependency manifests, README files, and
repository activity. DevReady uses these signals to build an
evidence-backed skill profile and compare it with job requirements.

**The goal:** help developers answer two practical questions:

1.  Which available jobs are closest to the skills I have demonstrated?
2.  Which required skills am I missing for a particular opportunity?

DevReady is designed for junior and mid-level developers who want a more
transparent starting point for exploring opportunities and identifying
skill gaps.

## How it works

``` mermaid
flowchart TD
    A[Developer enters GitHub username] --> B[React frontend]
    B --> C[FastAPI analysis endpoint]
    C --> D{Fresh GitHub snapshot?}
    D -- Yes --> E[Load stored snapshot]
    D -- No --> F[Rate-limited GitHub API fetch]
    F --> G[Save insert-only snapshot]
    G --> H[GitHub repository analyzer]
    E --> H
    H --> I[Demonstrated skills + evidence]
    J[Arbeitnow job feed] --> K[Background ingestion and normalization]
    K --> L[105-skill taxonomy]
    L --> M[(Neon PostgreSQL)]
    I --> N[Explainable matching engine]
    M --> N
    N --> O[Ranked jobs, missing skills, score breakdown]
    O --> B
```

There are two separate data paths:

-   **Background ingestion:** job postings are fetched from Arbeitnow,
    cleaned, normalized, tagged with skills, deduplicated, and stored in
    PostgreSQL.
-   **User analysis:** the API loads a GitHub profile (using a fresh
    snapshot when possible), derives demonstrated skills, reads
    already-stored jobs, and calculates explainable matches. A
    user-facing analysis does not call Arbeitnow.

## Features

### GitHub-based profile analysis

-   Accepts a GitHub username and analyses public repositories.
-   Considers up to 20 eligible repositories, prioritizing recently
    pushed repositories.
-   Uses GitHub language statistics, dependency manifests, README
    content, and repository activity.
-   Produces canonical demonstrated skills with evidence about where
    each skill was found.
-   Supports optional open-issue information.

### Job discovery

-   Ingests job postings from the Arbeitnow API.
-   Cleans HTML and normalizes job titles, locations, job types, and
    remote indicators.
-   Extracts required and preferred skills separately.
-   Provides stored-job listing with keyword, location, remote, and
    expiry filters.

### Explainable matching

-   Scores jobs using weighted skill coverage, language recency, and
    TF-IDF text similarity.
-   Returns matched skills, missing required skills, missing preferred
    skills, evidence, and score components.
-   Uses deterministic rules rather than an LLM-generated score.

### Reliability and data quality

-   15-minute GitHub profile snapshot cache.
-   Stale-snapshot fallback for temporary upstream failures.
-   Per-client and global GitHub fetch limits.
-   Content-hash deduplication for reposted jobs.
-   PostgreSQL advisory lock to prevent overlapping job syncs.
-   Versioned skill taxonomy and normalization metadata.
-   Sanitized API errors and secret-safe logging.

## Matching and scoring

The current live matcher combines three components:

\[ `\text{Score}`{=tex} = 100 `\times `{=tex}(0.65
`\times `{=tex}`\text{overlap}`{=tex} + 0.20
`\times `{=tex}`\text{recency}`{=tex} + 0.15
`\times `{=tex}`\text{TF-IDF}`{=tex}) \]

  ------------------------------------------------------------------------
  Component                                   Weight What it measures
  --------------------- ---------------------------- ---------------------
  Skill overlap                                  65% Weighted coverage of
                                                     the job's required
                                                     and preferred skills

  Recency                                        20% How recently the
                                                     developer used
                                                     required programming
                                                     languages in active
                                                     repositories

  TF-IDF similarity                              15% Text similarity
                                                     between the developer
                                                     profile and the job
                                                     description
  ------------------------------------------------------------------------

Required skills have weight `1.0`; preferred skills have weight `0.5`.
The overlap component measures coverage of the job's skills rather than
penalizing a developer for having additional skills.

The score is accompanied by an explanation. For example, a match can
show that FastAPI was found in a repository's `requirements.txt`, while
Docker is a missing required skill.

**Important:** the ONNX `all-MiniLM-L6-v2` embedding foundation and
`job_embeddings` table have been added, but embeddings are not yet used
by the live ranking path. The current production score remains the
overlap + recency + TF-IDF formula above.

## Technology stack

  -----------------------------------------------------------------------
  Layer                               Technology
  ----------------------------------- -----------------------------------
  Backend language                    Python 3.12

  API                                 FastAPI, Pydantic v2

  ORM and migrations                  SQLAlchemy 2 async, Alembic

  Production database                 Neon PostgreSQL

  Local/test database                 SQLite with aiosqlite

  HTTP clients                        httpx

  Skill extraction                    Curated taxonomy, aliases, compiled
                                      regular expressions

  Matching                            scikit-learn TF-IDF and cosine
                                      similarity

  Embedding foundation                all-MiniLM-L6-v2, ONNX Runtime

  Frontend                            React 18, TypeScript, Vite

  Styling and data                    Tailwind CSS, TanStack Query

  Frontend testing                    Vitest

  Backend testing and quality         pytest, pytest-asyncio, Ruff

  Hosting                             Render
  -----------------------------------------------------------------------

## Architecture

The backend follows a layered structure:

-   `api/` --- HTTP endpoints, request validation, response shaping, and
    error handling.
-   `services/` --- business logic such as GitHub analysis, profile
    caching, skill extraction, ingestion, and matching.
-   `repositories/` --- database access.
-   `clients/` --- external integrations for GitHub and Arbeitnow.
-   `models/` and `alembic/` --- database schema and versioned
    migrations.
-   `schemas/` --- API request and response contracts.
-   `data/` --- the curated skill taxonomy.

The frontend is a React + TypeScript application. Its main product areas
are Analyze, Jobs, Profile, and History. The History experience is
currently a UI placeholder; analyses are not yet persisted.

## API overview

The API is versioned under `/api/v1`. Interactive API documentation is
available at the deployed API's `/docs` route.

  -------------------------------------------------------------------------------
  Method                  Endpoint                        Purpose
  ----------------------- ------------------------------- -----------------------
  `POST`                  `/api/v1/analyses/github`       Analyse a GitHub
                                                          username and return
                                                          ranked job matches

  `GET`                   `/api/v1/profiles/{username}`   Retrieve a GitHub
                                                          profile with
                                                          repository-level
                                                          evidence

  `POST`                  `/api/v1/analyses/match`        Match an
                                                          already-fetched profile
                                                          payload against jobs

  `GET`                   `/api/v1/jobs`                  List stored job
                                                          postings

  `POST`                  `/api/v1/jobs/sync`             Trigger a protected
                                                          manual job-feed sync

  `GET`                   `/health`                       API liveness endpoint
  -------------------------------------------------------------------------------

The manual sync endpoint requires the configured `X-Sync-Token` header.
Do not expose the sync key in frontend code.

## Run locally

The repository contains separate `backend/` and `frontend/`
applications.

### Prerequisites

-   Python 3.12
-   Node.js and npm
-   A PostgreSQL database for production-like local development (SQLite
    is supported for local runs and tests)
-   A GitHub personal access token for authenticated GitHub API requests

### 1. Clone the repository

``` bash
git clone https://github.com/Pranavkr10/DevReady.git
cd DevReady
```

### 2. Configure the backend

``` bash
cd backend
python -m venv .venv
```

Activate the virtual environment:

``` bash
# Windows PowerShell
.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

Install the backend dependencies using the dependency file committed in
`backend/`:

``` bash
pip install -r requirements.txt
```

Create a backend `.env` file and set the variables described in
[Environment variables](#environment-variables). Use a local/test
database URL for development. Do not commit `.env` files or credentials.

Run database migrations against the intended database before starting
the API:

``` bash
alembic upgrade head
```

Start the FastAPI application using the ASGI application entry point
configured in the backend project. The API exposes interactive
documentation at `/docs`.

### 3. Configure and run the frontend

In a second terminal:

``` bash
cd frontend
npm ci
```

Create the frontend environment file and set `VITE_API_BASE_URL` to the
backend API's `/api/v1` base URL.

``` bash
npm run dev
```

Use the local URL printed by Vite to open the frontend.

> The exact ASGI import path and available npm scripts should be taken
> from the checked-out project configuration. This README intentionally
> does not guess an entry-point module or script name that may change.

## Environment variables

  ------------------------------------------------------------------------------
  Variable                       Application             Purpose
  ------------------------------ ----------------------- -----------------------
  `DATABASE_URL`                 Backend                 Pooled PostgreSQL URL
                                                         used by the application

  `DATABASE_URL_UNPOOLED`        Backend                 Direct PostgreSQL URL
                                                         used for migrations and
                                                         the session advisory
                                                         lock

  `GITHUB_TOKEN`                 Backend                 GitHub API
                                                         authentication

  `JOB_SYNC_API_KEY`             Backend                 Secret for the
                                                         protected manual
                                                         job-sync endpoint

  `CORS_ORIGINS`                 Backend                 Allowed frontend
                                                         origins

  `VITE_API_BASE_URL`            Frontend                Public API base URL,
                                                         including `/api/v1`

  `DEVREADY_TEST_POSTGRES_URL`   Tests                   Optional disposable
                                                         PostgreSQL test
                                                         database for
                                                         PostgreSQL-marked tests
  ------------------------------------------------------------------------------

Only public configuration belongs in `VITE_` variables. Never put
database URLs, GitHub tokens, or sync secrets in frontend environment
variables.

## Testing

The project has separate backend and frontend test suites.

-   **Backend:** pytest unit and integration tests, including API
    behavior, cache rules, skill extraction, error handling, ingestion,
    and concurrency.
-   **PostgreSQL-marked tests:** run with `pytest -m postgres` when
    `DEVREADY_TEST_POSTGRES_URL` points to a disposable test database.
-   **Model-marked tests:** run with `pytest -m model` against the
    pinned ONNX model assets.
-   **Frontend:** Vitest tests for pages and API service behavior.
-   **Code quality:** Ruff for Python linting/formatting and the
    configured frontend lint/build checks.

Latest recorded run in the engineering notes (12 December 2026): backend
815 passed, 25 skipped, and 1 failed; frontend 91 passed, with lint and
build green. The single backend failure was identified as a Windows
line-ending/hash mismatch in the taxonomy JSON. Re-run the suites in
your environment before treating this as the current status.

## Current limitations and roadmap

DevReady is deployed and its main GitHub-to-job-analysis flow is wired
to the real API. The following items are intentionally not presented as
completed features:

-   **Hybrid semantic ranking:** ONNX model and embedding storage
    foundation exist, but the live matcher still uses TF-IDF.
-   **Saved analysis history:** analyses are not persisted yet; the
    History page is a placeholder.
-   **Readiness semantics:** the displayed readiness value is currently
    the best job-match score, not a separately trained role-readiness
    model. The selected target role is echoed but does not currently
    change ranking.
-   **Additional filters:** employment type, minimum salary, and
    posted-after values are accepted but reported as ignored rather than
    applied. Current username analysis applies remote and location
    filters.
-   **Candidate scope:** each username analysis scores up to the 200
    most recently seen active eligible jobs and returns the top 20.
-   **GitHub scope:** public repositories only, up to 20 repositories;
    private-repository OAuth is not implemented.
-   **Job coverage:** one source (Arbeitnow), with a feed that is
    primarily oriented toward the German market.
-   **Operations:** scheduled six-hour job sync, readiness checks,
    structured JSON logs, and error monitoring remain planned. The free
    Render API service may sleep while idle, causing a cold start.
-   **Rate limiting:** the GitHub fetch limiter is in-memory and
    designed for the current single-instance deployment; it would need
    shared storage if the API scales horizontally.

## Deployment

The deployed system uses:

-   **Frontend:** Render static site, built from the `frontend/` Vite
    application.
-   **Backend:** Render Python web service.
-   **Database:** Neon PostgreSQL.
-   **External services:** GitHub API for developer profiles and
    Arbeitnow API for job ingestion.

The backend uses the pooled database URL for normal application traffic
and the direct URL for migrations and the PostgreSQL session advisory
lock. Migrations are a separate reviewed release step and are not run
automatically on application startup.

-   Live application: https://devready-29xc.onrender.com
-   API documentation: https://devready-api.onrender.com/docs

## Project documentation

For a deeper explanation of the product workflow, architecture, matching
formula, data model, ingestion decisions, caching, concurrency handling,
testing strategy, deployment, and known limitations, see
**[PROJECT_WALKTHROUGH.md](./PROJECT_WALKTHROUGH.md)**.

------------------------------------------------------------------------

## Author

**Pranav Kumar**\
B.Tech --- Information Technology

-   GitHub: [@Pranavkr10](https://github.com/Pranavkr10)
-   Project: [DevReady](https://github.com/Pranavkr10/DevReady)
-   Live demo:
    [devready-29xc.onrender.com](https://devready-29xc.onrender.com)

------------------------------------------------------------------------

*DevReady is a portfolio and learning project. Job matches are
informational signals based on available public GitHub evidence and
stored job descriptions; they are not guarantees of hiring outcomes or a
substitute for reviewing the original job posting.*
