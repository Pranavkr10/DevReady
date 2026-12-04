"""Unit tests for skill overlap, TF-IDF, recency, and combined scoring matchers."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.services.github_analyzer import RepoAnalysisInput, analyze_github_profile
from app.services.matchers.base import MatchTarget, ScoringWeights
from app.services.matchers.recency import compute_recency_bonus
from app.services.matchers.scoring import ExplainableMatchEngine
from app.services.matchers.skill_matcher import compute_skill_match
from app.services.matchers.tfidf import TfidfMatcher, build_profile_text
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy

REF_TIME = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def _sample_profile(taxonomy: SkillTaxonomy):
    repos = [
        RepoAnalysisInput(
            name="backend-api",
            pushed_at="2026-11-25T10:00:00Z",
            primary_language="Python",
            languages={"Python": 30_000},
            readme="Async FastAPI backend with PostgreSQL and Docker.",
            requirements_txt="fastapi==0.115.0\n",
        )
    ]
    return analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)


def test_skill_overlap_jaccard_and_evidence(taxonomy: SkillTaxonomy) -> None:
    profile = _sample_profile(taxonomy)
    # Profile demonstrated skills: Docker, FastAPI, PostgreSQL, Python (4 skills)
    job = MatchTarget(
        job_id="j1",
        title="Backend Engineer",
        company="Acme",
        url="https://example.com/j1",
        description_clean="Python FastAPI Redis Kubernetes",
        required_skills=("Python", "FastAPI", "Redis"),
        preferred_skills=("Kubernetes", "Docker"),
    )

    breakdown = compute_skill_match(profile, job)

    # Profile={Docker, FastAPI, PostgreSQL, Python} (4)
    # Job={Docker, FastAPI, Kubernetes, Python, Redis} (5)
    # Intersection={Docker, FastAPI, Python} (3), Union=6 -> Jaccard 3/6 = 0.5
    assert breakdown.jaccard == pytest.approx(0.5)
    # Weighted coverage: required {Python, FastAPI, Redis} x1.0 -> 2 of 3 covered,
    # preferred {Kubernetes, Docker} x0.5 -> 1 of 2 covered.
    # (2*1.0 + 1*0.5) / (3*1.0 + 2*0.5) = 2.5 / 4.0 = 0.625
    assert breakdown.overlap_score == pytest.approx(0.625)
    assert breakdown.matched_skills == ("Docker", "FastAPI", "Python")
    assert breakdown.missing_required_skills == ("Redis",)
    assert breakdown.missing_preferred_skills == ("Kubernetes",)
    assert set(breakdown.evidence.keys()) == {"Docker", "FastAPI", "Python"}
    assert breakdown.evidence["FastAPI"][0].repo_name == "backend-api"


def test_overlap_does_not_penalize_broad_profiles(taxonomy: SkillTaxonomy) -> None:
    focused_repos = [
        RepoAnalysisInput(
            name="api",
            pushed_at="2026-11-20T00:00:00Z",
            primary_language="Python",
            languages={"Python": 9_000},
            requirements_txt="fastapi\nsqlalchemy\n",
        )
    ]
    broad_repos = focused_repos + [
        RepoAnalysisInput(
            name=f"side-{lang.lower()}",
            pushed_at="2026-11-20T00:00:00Z",
            primary_language=lang,
            languages={lang: 1_000},
        )
        for lang in ("Go", "Rust", "Java", "Ruby")
    ]
    job = MatchTarget(
        job_id="j-be",
        title="Backend Engineer",
        company="Acme",
        url="https://example.com/be",
        description_clean="Python FastAPI SQLAlchemy",
        required_skills=("Python", "FastAPI", "SQLAlchemy"),
    )

    focused = compute_skill_match(
        analyze_github_profile("f", focused_repos, taxonomy, reference_time=REF_TIME), job
    )
    broad = compute_skill_match(
        analyze_github_profile("b", broad_repos, taxonomy, reference_time=REF_TIME), job
    )

    # Both developers prove every required skill -> full coverage for both.
    assert focused.overlap_score == pytest.approx(1.0)
    assert broad.overlap_score == pytest.approx(1.0)
    # Jaccard is still reported and does drop for the broad profile.
    assert broad.jaccard < focused.jaccard


def test_skill_overlap_empty_profile_and_empty_job_skills(
    taxonomy: SkillTaxonomy,
) -> None:
    empty_profile = analyze_github_profile("empty", [], taxonomy, reference_time=REF_TIME)
    profile = _sample_profile(taxonomy)

    job_with_skills = MatchTarget(
        job_id="j1",
        title="Python Dev",
        company="Acme",
        url="https://example.com/j1",
        description_clean="Python",
        required_skills=("Python",),
    )
    empty_job = MatchTarget(
        job_id="j2",
        title="Generalist",
        company="Acme",
        url="https://example.com/j2",
        description_clean="",
        required_skills=(),
        preferred_skills=(),
    )

    res_empty_profile = compute_skill_match(empty_profile, job_with_skills)
    assert res_empty_profile.overlap_score == 0.0
    assert res_empty_profile.matched_skills == ()
    assert res_empty_profile.missing_required_skills == ("Python",)
    assert res_empty_profile.evidence == {}

    res_empty_job = compute_skill_match(profile, empty_job)
    assert res_empty_job.overlap_score == 0.0
    assert res_empty_job.matched_skills == ()


def test_tfidf_similarity_and_vectorizer_caching(taxonomy: SkillTaxonomy) -> None:
    profile = _sample_profile(taxonomy)
    profile_text = build_profile_text(
        profile,
        readme_texts=["Building async FastAPI microservices with PostgreSQL and Docker."],
    )

    backend_job = MatchTarget(
        job_id="j-backend",
        title="FastAPI Engineer",
        company="Acme",
        url="https://example.com/1",
        description_clean="Build async FastAPI microservices backed by PostgreSQL and Docker.",
    )
    mobile_job = MatchTarget(
        job_id="j-mobile",
        title="iOS Developer",
        company="Beta",
        url="https://example.com/2",
        description_clean="Native SwiftUI iOS animations and CoreData offline storage.",
    )

    matcher = TfidfMatcher()
    scores = matcher.score_batch(profile_text, [backend_job, mobile_job])
    assert scores[0] > scores[1]
    assert 0.0 < scores[0] <= 1.0

    cached_ref = matcher._cached_corpus
    scores_repeat = matcher.score_batch(profile_text, [backend_job, mobile_job])
    assert scores_repeat == scores
    # Vectorizer and sparse matrix must be reused without refitting.
    assert matcher._cached_corpus is cached_ref


def test_tfidf_handles_empty_and_stopwords_safely() -> None:
    matcher = TfidfMatcher()
    assert matcher.similarity("", "Python backend developer") == 0.0
    assert matcher.similarity("Python backend developer", "") == 0.0
    assert matcher.similarity("and the or", "of in to") == 0.0


def test_recency_scoring_uses_commit_timestamps_and_avoids_unearned_bonuses(
    taxonomy: SkillTaxonomy,
) -> None:
    profile = _sample_profile(taxonomy)
    python_job = MatchTarget(
        job_id="j-py",
        title="Python Dev",
        company="Acme",
        url="https://example.com/1",
        description_clean="Python FastAPI",
        required_skills=("Python", "FastAPI"),
    )
    no_lang_job = MatchTarget(
        job_id="j-nolang",
        title="Docker Dev",
        company="Acme",
        url="https://example.com/2",
        description_clean="Docker",
        required_skills=("Docker",),
    )

    # Recent commit (<30 days) in matching required language -> 1.0
    score_recent = compute_recency_bonus(
        profile,
        python_job,
        taxonomy=taxonomy,
        commit_timestamps_by_repo={"backend-api": "2026-11-20T12:00:00Z"},
        reference_time=REF_TIME,
    )
    assert score_recent == pytest.approx(1.0)

    # Missing commit timestamps -> falls back to repo pushed_at (2026-11-25, <30 days)
    score_fallback = compute_recency_bonus(
        profile,
        python_job,
        taxonomy=taxonomy,
        commit_timestamps_by_repo=None,
        reference_time=REF_TIME,
    )
    assert score_fallback == pytest.approx(1.0)

    # Fallback disabled and no commit timestamps -> 0.0
    score_missing = compute_recency_bonus(
        profile,
        python_job,
        taxonomy=taxonomy,
        commit_timestamps_by_repo=None,
        reference_time=REF_TIME,
        fallback_to_pushed_at=False,
    )
    assert score_missing == 0.0

    # Explicit stale commit timestamp wins over a recent pushed_at

    score_stale = compute_recency_bonus(
        profile,
        python_job,
        taxonomy=taxonomy,
        commit_timestamps_by_repo={"backend-api": "2024-01-01T00:00:00Z"},
        reference_time=REF_TIME,
    )
    assert score_stale == 0.0

    # Job with no required programming language -> 0.0
    score_no_lang = compute_recency_bonus(
        profile,
        no_lang_job,
        taxonomy=taxonomy,
        commit_timestamps_by_repo={"backend-api": "2026-11-20T12:00:00Z"},
        reference_time=REF_TIME,
    )
    assert score_no_lang == 0.0


def test_combined_scoring_formula_and_custom_weights(taxonomy: SkillTaxonomy) -> None:
    profile = _sample_profile(taxonomy)
    job = MatchTarget(
        job_id="j1",
        title="Backend Engineer",
        company="Acme",
        url="https://example.com/1",
        description_clean="Python FastAPI PostgreSQL Docker backend systems",
        required_skills=("Python", "FastAPI", "PostgreSQL", "Docker"),
        preferred_skills=(),
    )

    engine = ExplainableMatchEngine(taxonomy=taxonomy)
    results = engine.score_jobs(
        profile,
        [job],
        readme_texts=["Async FastAPI backend with PostgreSQL and Docker."],
        commit_timestamps_by_repo={"backend-api": "2026-11-28T00:00:00Z"},
        reference_time=REF_TIME,
    )

    assert len(results) == 1
    res = results[0]
    expected = round(
        100.0 * (0.65 * res.overlap_score + 0.20 * res.recency_bonus + 0.15 * res.tfidf_similarity),
        2,
    )
    assert res.overlap_score == pytest.approx(1.0)
    assert res.recency_bonus == pytest.approx(1.0)
    assert res.match_score == pytest.approx(expected)
    assert res.matched_skills == ("Docker", "FastAPI", "PostgreSQL", "Python")
    assert res.missing_required_skills == ()
    assert res.missing_preferred_skills == ()
    assert "Python" in res.evidence

    custom_engine = ExplainableMatchEngine(
        taxonomy=taxonomy,
        weights=ScoringWeights(overlap=1.0, recency=0.0, tfidf=0.0),
    )
    custom_res = custom_engine.score_jobs(profile, [job], reference_time=REF_TIME)[0]
    assert custom_res.match_score == pytest.approx(100.0)


def test_invalid_scoring_weights_raise_value_error() -> None:
    with pytest.raises(ValueError):
        ScoringWeights(overlap=-0.1, recency=0.5, tfidf=0.5)
    with pytest.raises(ValueError):
        ScoringWeights(overlap=0.0, recency=0.0, tfidf=0.0)
