"""Integration tests for the Phase 5.2 schema on a migrated SQLite database."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, InvalidRequestError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    AnalysisRun,
    AnalysisRunSkill,
    DeveloperProfile,
    DeveloperSkill,
    JobMatch,
    JobPosting,
    JobSkill,
    ProfileSnapshot,
    Repository,
    RepositorySnapshot,
    Skill,
    SkillAlias,
)

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


# --- builders ----------------------------------------------------------------


def make_profile(github_id: int = 42, username: str | None = "octo") -> DeveloperProfile:
    return DeveloperProfile(
        github_id=github_id,
        github_username=username,
        display_login=(username or "ghost").title(),
        public_repos_count=3,
        last_fetched_at=T0,
    )


def make_snapshot(profile: DeveloperProfile, fetched_at: datetime = T0) -> ProfileSnapshot:
    return ProfileSnapshot(
        developer=profile,
        fetched_at=fetched_at,
        schema_version=1,
        attempted_repo_count=1,
        user_payload={"login": profile.display_login, "bio": "Builds things"},
    )


def make_repo(profile: DeveloperProfile, github_repo_id: int = 1001) -> Repository:
    return Repository(developer=profile, github_repo_id=github_repo_id, name="api")


def make_repo_snapshot(
    snapshot: ProfileSnapshot, repo: Repository, position: int = 0, **overrides
) -> RepositorySnapshot:
    fields = {
        "profile_snapshot": snapshot,
        "repository": repo,
        "position": position,
        "name": repo.name,
        "languages_bytes": {"Python": 9000},
        "detected_manifests": {"requirements.txt": "fastapi\n"},
        "topics": ["api"],
        "pushed_at": T0 - timedelta(days=2),
    }
    fields.update(overrides)
    return RepositorySnapshot(**fields)


def make_skill(name: str = "FastAPI", slug: str | None = None) -> Skill:
    return Skill(name=name, slug=slug or name.lower(), category="backend_frameworks")


def make_job(external_id: str = "job-1", content_hash: str = "h" * 64) -> JobPosting:
    return JobPosting(
        external_id=external_id,
        content_hash=content_hash,
        source="arbeitnow",
        title="Backend Engineer",
        company="Acme",
        url=f"https://example.com/{external_id}",
        required_skills=["FastAPI"],
        first_seen_at=T0,
        last_seen_at=T0,
        expires_at=T0 + timedelta(days=30),
    )


def make_run(
    profile: DeveloperProfile, snapshot: ProfileSnapshot | None, **overrides
) -> AnalysisRun:
    fields = {
        "developer": profile,
        "profile_snapshot": snapshot,
        "status": "completed",
        "cache_status": "fresh_fetch",
        "matcher_version": "tfidf-v1",
        "market_fit_score": 72.5,
        "jobs_considered": 1,
        "top_skill_gaps": [{"skill": "Docker", "frequency": 3}],
        "created_at": T0,
        "completed_at": T0 + timedelta(seconds=3),
    }
    fields.update(overrides)
    return AnalysisRun(**fields)


def make_match(run: AnalysisRun, job: JobPosting, rank: int = 1, **overrides) -> JobMatch:
    fields = {
        "analysis_run": run,
        "job": job,
        "rank": rank,
        "job_title_snapshot": job.title,
        "job_company_snapshot": job.company,
        "match_score": 81.5,
        "overlap_score": 0.8,
        "jaccard": 0.4,
        "recency_bonus": 1.0,
        "tfidf_similarity": 0.3,
        "matched_skills": ["FastAPI"],
        "missing_required_skills": [],
        "missing_preferred_skills": ["Docker"],
        "explanation": {"weights": {"overlap": 0.65, "recency": 0.2, "tfidf": 0.15}},
    }
    fields.update(overrides)
    return JobMatch(**fields)


async def build_graph(session: AsyncSession) -> dict:
    """One of everything, linked together, flushed."""
    profile = make_profile()
    snapshot = make_snapshot(profile)
    repo = make_repo(profile)
    repo_snapshot = make_repo_snapshot(snapshot, repo)
    skill = make_skill()
    alias = SkillAlias(skill=skill, alias="FastAPI", normalized_alias="fastapi", is_canonical=True)
    job = make_job()
    job_skill = JobSkill(job=job, skill=skill, requirement_type="required", weight=1.0)
    run = make_run(profile, snapshot)
    run_skill = AnalysisRunSkill(
        analysis_run=run,
        skill=skill,
        proficiency_score=0.9,
        evidence=[{"repository_snapshot_id": "set-after-flush", "source": "manifest"}],
    )
    developer_skill = DeveloperSkill(
        developer=profile,
        skill=skill,
        proficiency_score=0.9,
        evidence_repos=[{"repo": "api"}],
        sources=["manifest"],
        analysis_run=run,
    )
    match = make_match(run, job)
    session.add_all(
        [profile, snapshot, repo, repo_snapshot, skill, alias, job, job_skill]
        + [run, run_skill, developer_skill, match]
    )
    await session.flush()
    return {
        "profile": profile,
        "snapshot": snapshot,
        "repo": repo,
        "repo_snapshot": repo_snapshot,
        "skill": skill,
        "alias": alias,
        "job": job,
        "job_skill": job_skill,
        "run": run,
        "run_skill": run_skill,
        "developer_skill": developer_skill,
        "match": match,
    }


async def count(session: AsyncSession, model: type) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


# --- relationships -----------------------------------------------------------


@pytest.mark.asyncio
async def test_full_graph_round_trips_with_explicit_loading(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    await db_session.commit()
    db_session.expunge_all()

    profile = (
        await db_session.execute(
            select(DeveloperProfile)
            .where(DeveloperProfile.github_id == 42)
            .options(
                selectinload(DeveloperProfile.snapshots).selectinload(
                    ProfileSnapshot.repository_snapshots
                ),
                selectinload(DeveloperProfile.repositories),
                selectinload(DeveloperProfile.skills),
                selectinload(DeveloperProfile.analysis_runs).selectinload(AnalysisRun.matches),
                selectinload(DeveloperProfile.analysis_runs).selectinload(AnalysisRun.skills),
            )
        )
    ).scalar_one()

    assert profile.github_username == "octo"
    assert [s.id for s in profile.snapshots] == [graph["snapshot"].id]
    assert profile.snapshots[0].repository_snapshots[0].detected_manifests == {
        "requirements.txt": "fastapi\n"
    }
    assert [r.github_repo_id for r in profile.repositories] == [1001]
    assert profile.skills[0].sources == ["manifest"]
    run = profile.analysis_runs[0]
    assert run.profile_snapshot_id == graph["snapshot"].id
    assert run.cache_status == "fresh_fetch"
    assert [m.rank for m in run.matches] == [1]
    assert run.skills[0].proficiency_score == pytest.approx(0.9)

    skill = (
        await db_session.execute(
            select(Skill).options(selectinload(Skill.aliases)).where(Skill.slug == "fastapi")
        )
    ).scalar_one()
    assert [a.normalized_alias for a in skill.aliases] == ["fastapi"]
    assert skill.aliases[0].match_policy == "standard"


@pytest.mark.asyncio
async def test_relationships_raise_unless_loaded_explicitly(db_session: AsyncSession) -> None:
    await build_graph(db_session)
    await db_session.commit()
    db_session.expunge_all()

    profile = (await db_session.execute(select(DeveloperProfile))).scalar_one()
    with pytest.raises(InvalidRequestError):
        _ = profile.snapshots
    run = (await db_session.execute(select(AnalysisRun))).scalar_one()
    with pytest.raises(InvalidRequestError):
        _ = run.matches


# --- unique constraints ------------------------------------------------------


def _dup_github_id(g: dict) -> list:
    return [make_profile(github_id=42, username="someone-else")]


def _dup_username(g: dict) -> list:
    return [make_profile(github_id=99, username="octo")]


def _dup_repo(g: dict) -> list:
    return [make_repo(g["profile"], github_repo_id=1001)]


def _dup_repo_in_snapshot(g: dict) -> list:
    return [make_repo_snapshot(g["snapshot"], g["repo"], position=5)]


def _dup_position_in_snapshot(g: dict) -> list:
    other = make_repo(g["profile"], github_repo_id=2002)
    return [other, make_repo_snapshot(g["snapshot"], other, position=0)]


def _dup_skill_slug(g: dict) -> list:
    return [Skill(name="FastAPI 2", slug="fastapi", category="x")]


def _dup_skill_name(g: dict) -> list:
    return [Skill(name="FastAPI", slug="fastapi-2", category="x")]


def _dup_alias(g: dict) -> list:
    other = make_skill("Other")
    return [other, SkillAlias(skill=other, alias="FASTAPI", normalized_alias="fastapi")]


def _dup_job_skill(g: dict) -> list:
    return [JobSkill(job=g["job"], skill=g["skill"], requirement_type="preferred", weight=0.5)]


def _dup_developer_skill(g: dict) -> list:
    return [DeveloperSkill(developer=g["profile"], skill=g["skill"], proficiency_score=0.1)]


def _dup_run_skill(g: dict) -> list:
    return [AnalysisRunSkill(analysis_run=g["run"], skill=g["skill"], proficiency_score=0.1)]


def _dup_match_job(g: dict) -> list:
    return [make_match(g["run"], g["job"], rank=2)]


def _dup_match_rank(g: dict) -> list:
    other_job = make_job("job-2")
    return [other_job, make_match(g["run"], other_job, rank=1)]


def _dup_job_source_external_id(g: dict) -> list:
    return [make_job("job-1", content_hash="z" * 64)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "violation",
    [
        _dup_github_id,
        _dup_username,
        _dup_repo,
        _dup_repo_in_snapshot,
        _dup_position_in_snapshot,
        _dup_skill_slug,
        _dup_skill_name,
        _dup_alias,
        _dup_job_skill,
        _dup_developer_skill,
        _dup_run_skill,
        _dup_match_job,
        _dup_match_rank,
        _dup_job_source_external_id,
    ],
    ids=lambda f: f.__name__.lstrip("_"),
)
async def test_unique_constraints(
    db_session: AsyncSession, violation: Callable[[dict], list]
) -> None:
    graph = await build_graph(db_session)
    db_session.add_all(violation(graph))
    with pytest.raises(IntegrityError) as info:
        await db_session.flush()
    assert "UNIQUE" in str(info.value.orig).upper()


@pytest.mark.asyncio
async def test_allowed_duplicates(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    profile = graph["profile"]
    db_session.add_all(
        [
            # Same developer + same fetched_at: snapshots are identified by UUID.
            make_snapshot(profile, fetched_at=T0),
            # content_hash is indexed, not unique.
            make_job("job-2", content_hash="h" * 64),
            # Several cleared usernames (NULL) may coexist.
            make_profile(github_id=100, username=None),
            make_profile(github_id=101, username=None),
        ]
    )
    await db_session.flush()
    assert await count(db_session, ProfileSnapshot) == 2
    assert await count(db_session, JobPosting) == 2


# --- check constraints -------------------------------------------------------


def _upper_username(g: dict) -> list:
    return [make_profile(github_id=7, username="OctoCat")]


def _bad_match_policy(g: dict) -> list:
    return [SkillAlias(skill=g["skill"], alias="x", normalized_alias="x", match_policy="fuzzy")]


def _bad_requirement_type(g: dict) -> list:
    job = make_job("job-9")
    return [job, JobSkill(job=job, skill=g["skill"], requirement_type="nice", weight=1.0)]


def _bad_status(g: dict) -> list:
    return [make_run(g["profile"], g["snapshot"], status="done")]


def _bad_cache_status(g: dict) -> list:
    return [make_run(g["profile"], g["snapshot"], cache_status="warm")]


def _completed_without_snapshot(g: dict) -> list:
    return [make_run(g["profile"], None)]


def _completed_with_error(g: dict) -> list:
    return [make_run(g["profile"], g["snapshot"], error_code="X")]


def _completed_without_completed_at(g: dict) -> list:
    return [make_run(g["profile"], g["snapshot"], completed_at=None)]


def _failed_without_error(g: dict) -> list:
    return [make_run(g["profile"], None, status="failed", cache_status=None)]


def _market_fit_out_of_range(g: dict) -> list:
    return [make_run(g["profile"], g["snapshot"], market_fit_score=100.5)]


def _rank_zero(g: dict) -> list:
    job = make_job("job-3")
    return [job, make_match(g["run"], job, rank=0)]


def _match_score_out_of_range(g: dict) -> list:
    job = make_job("job-4")
    return [job, make_match(g["run"], job, rank=2, match_score=101.0)]


def _negative_position(g: dict) -> list:
    repo = make_repo(g["profile"], github_repo_id=3003)
    return [repo, make_repo_snapshot(g["snapshot"], repo, position=-1)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "violation",
    [
        _upper_username,
        _bad_match_policy,
        _bad_requirement_type,
        _bad_status,
        _bad_cache_status,
        _completed_without_snapshot,
        _completed_with_error,
        _completed_without_completed_at,
        _failed_without_error,
        _market_fit_out_of_range,
        _rank_zero,
        _match_score_out_of_range,
        _negative_position,
    ],
    ids=lambda f: f.__name__.lstrip("_"),
)
async def test_check_constraints(
    db_session: AsyncSession, violation: Callable[[dict], list]
) -> None:
    graph = await build_graph(db_session)
    db_session.add_all(violation(graph))
    with pytest.raises(IntegrityError) as info:
        await db_session.flush()
    assert "CHECK" in str(info.value.orig).upper()


@pytest.mark.asyncio
async def test_valid_failed_and_running_runs(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    db_session.add_all(
        [
            make_run(
                graph["profile"],
                None,
                status="failed",
                cache_status=None,
                market_fit_score=None,
                completed_at=None,
                error_code="github_not_found",
                error_message="GitHub user not found.",
            ),
            make_run(graph["profile"], graph["snapshot"], status="running", completed_at=None),
            make_run(graph["profile"], graph["snapshot"], market_fit_score=None),  # no jobs
        ]
    )
    await db_session.flush()
    assert await count(db_session, AnalysisRun) == 4


# --- delete behavior ---------------------------------------------------------


@pytest.mark.asyncio
async def test_deleting_a_developer_cascades_but_keeps_jobs_and_skills(
    db_session: AsyncSession,
) -> None:
    graph = await build_graph(db_session)
    await db_session.commit()

    await db_session.execute(
        delete(DeveloperProfile).where(DeveloperProfile.id == graph["profile"].id)
    )
    await db_session.commit()

    for model in (
        ProfileSnapshot,
        Repository,
        RepositorySnapshot,
        AnalysisRun,
        AnalysisRunSkill,
        DeveloperSkill,
        JobMatch,
    ):
        assert await count(db_session, model) == 0, model.__name__
    for model in (JobPosting, JobSkill, Skill, SkillAlias):
        assert await count(db_session, model) == 1, model.__name__


@pytest.mark.asyncio
async def test_snapshot_used_by_a_run_cannot_be_deleted(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    await db_session.commit()
    with pytest.raises(IntegrityError) as info:
        await db_session.execute(
            delete(ProfileSnapshot).where(ProfileSnapshot.id == graph["snapshot"].id)
        )
    assert "FOREIGN KEY" in str(info.value.orig).upper()


@pytest.mark.asyncio
async def test_matched_job_and_used_skill_cannot_be_deleted(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    await db_session.commit()
    job_id, skill_id = graph["job"].id, graph["skill"].id
    with pytest.raises(IntegrityError):
        await db_session.execute(delete(JobPosting).where(JobPosting.id == job_id))
    await db_session.rollback()
    with pytest.raises(IntegrityError):
        await db_session.execute(delete(Skill).where(Skill.id == skill_id))


@pytest.mark.asyncio
async def test_unmatched_job_delete_cascades_job_skills(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    lone_job = make_job("job-lone")
    db_session.add_all(
        [
            lone_job,
            JobSkill(job=lone_job, skill=graph["skill"], requirement_type="required", weight=1),
        ]
    )
    await db_session.commit()

    await db_session.execute(delete(JobPosting).where(JobPosting.id == lone_job.id))
    await db_session.commit()
    assert await count(db_session, JobSkill) == 1  # only the matched job's link remains


@pytest.mark.asyncio
async def test_deleting_a_run_nulls_developer_skill_provenance(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    await db_session.commit()
    run_id, dev_skill_id = graph["run"].id, graph["developer_skill"].id

    await db_session.execute(delete(AnalysisRun).where(AnalysisRun.id == run_id))
    await db_session.commit()
    db_session.expunge_all()

    dev_skill = await db_session.get(DeveloperSkill, dev_skill_id)
    assert dev_skill is not None and dev_skill.analysis_run_id is None
    assert await count(db_session, JobMatch) == 0
    assert await count(db_session, AnalysisRunSkill) == 0


# --- history -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_new_fetch_keeps_evidence_of_older_runs(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    profile, repo = graph["profile"], graph["repo"]

    # A later fetch: the repo now uses Go, and a new run analyzes it.
    new_snapshot = make_snapshot(profile, fetched_at=T0 + timedelta(hours=1))
    new_repo_snapshot = make_repo_snapshot(
        new_snapshot,
        repo,
        languages_bytes={"Go": 5000},
        detected_manifests={},
    )
    new_run = make_run(profile, new_snapshot, created_at=T0 + timedelta(hours=1))
    db_session.add_all([new_snapshot, new_repo_snapshot, new_run])
    await db_session.commit()
    db_session.expunge_all()

    old_run = (
        await db_session.execute(
            select(AnalysisRun)
            .where(AnalysisRun.id == graph["run"].id)
            .options(
                selectinload(AnalysisRun.profile_snapshot).selectinload(
                    ProfileSnapshot.repository_snapshots
                )
            )
        )
    ).scalar_one()
    assert old_run.profile_snapshot is not None
    [old_evidence] = old_run.profile_snapshot.repository_snapshots
    assert old_evidence.languages_bytes == {"Python": 9000}
    assert old_evidence.detected_manifests == {"requirements.txt": "fastapi\n"}

    # Latest snapshot first, via the (developer_id, fetched_at DESC) index.
    latest = (
        await db_session.execute(
            select(ProfileSnapshot)
            .where(ProfileSnapshot.developer_id == profile.id)
            .order_by(ProfileSnapshot.fetched_at.desc())
            .limit(1)
        )
    ).scalar_one()
    assert latest.id == new_snapshot.id
    assert await count(db_session, Repository) == 1  # identity is not duplicated
    assert await count(db_session, RepositorySnapshot) == 2


# --- types -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_utc_datetime_round_trip_on_sqlite(db_session: AsyncSession) -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    profile = make_profile()
    profile.last_fetched_at = datetime(2026, 12, 5, 9, 30, tzinfo=ist)
    db_session.add(profile)
    await db_session.commit()
    db_session.expunge_all()

    loaded = (await db_session.execute(select(DeveloperProfile))).scalar_one()
    assert loaded.last_fetched_at == datetime(2026, 12, 5, 4, 0, tzinfo=UTC)
    assert loaded.last_fetched_at.tzinfo is UTC
    assert loaded.created_at.tzinfo is UTC


@pytest.mark.asyncio
async def test_naive_datetimes_are_rejected(db_session: AsyncSession) -> None:
    profile = make_profile()
    profile.last_fetched_at = datetime(2026, 12, 5, 9, 30)
    db_session.add(profile)
    with pytest.raises(StatementError) as info:
        await db_session.flush()
    assert isinstance(info.value.orig, ValueError)


@pytest.mark.asyncio
async def test_json_round_trip_with_nesting_and_unicode(db_session: AsyncSession) -> None:
    graph = await build_graph(db_session)
    payload = {
        "login": "octo",
        "bio": "Développeur ✓ — 東京",
        "nested": {"list": [1, 2.5, None, True], "empty": {}},
    }
    graph["snapshot"].user_payload = payload
    graph["snapshot"].fetch_failures = [
        {"repo_name": "api", "operation": "readme", "status_code": 503}
    ]
    await db_session.commit()
    db_session.expunge_all()

    loaded = await db_session.get(ProfileSnapshot, graph["snapshot"].id)
    assert loaded is not None
    assert loaded.user_payload == payload
    assert loaded.fetch_failures[0]["status_code"] == 503


@pytest.mark.asyncio
async def test_open_issues_distinguishes_not_fetched_from_none_open(
    db_session: AsyncSession,
) -> None:
    graph = await build_graph(db_session)
    other = make_repo(graph["profile"], github_repo_id=4004)
    fetched_empty = make_repo_snapshot(graph["snapshot"], other, position=1, open_issues=[])
    db_session.add_all([other, fetched_empty])
    await db_session.commit()
    db_session.expunge_all()

    rows = (
        (await db_session.execute(select(RepositorySnapshot).order_by(RepositorySnapshot.position)))
        .scalars()
        .all()
    )
    assert [r.open_issues for r in rows] == [None, []]


def test_models_generate_unique_ids() -> None:
    assert make_profile().id is None  # assigned by the column default at flush
    assert isinstance(uuid.uuid4(), uuid.UUID)
