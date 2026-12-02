"""Unit tests for the pure GitHub repository analyzer."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.clients.github_client import GitHubIssue, GitHubRepository
from app.services.github_analyzer import (
    GitHubAnalyzer,
    RepoAnalysisInput,
    analyze_github_profile,
)
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy

REF_TIME = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def test_empty_github_profile(taxonomy: SkillTaxonomy) -> None:
    result = analyze_github_profile("empty-dev", [], taxonomy, reference_time=REF_TIME)

    assert result.username == "empty-dev"
    assert result.repos == ()
    assert result.demonstrated_skills == {}
    assert result.language_distribution == {}
    assert result.commit_recency_days is None
    assert result.open_issues == ()


def test_multiple_repositories_and_deterministic_output(taxonomy: SkillTaxonomy) -> None:
    repos = [
        RepoAnalysisInput(
            name="api-service",
            pushed_at="2026-11-25T10:00:00Z",
            primary_language="Python",
            languages={"Python": 40_000, "Dockerfile": 1_200},
            readme="Built with FastAPI and PostgreSQL.",
            requirements_txt="fastapi==0.115.0\nsqlalchemy>=2.0\n",
        ),
        RepoAnalysisInput(
            name="web-ui",
            pushed_at="2026-10-15T08:00:00Z",
            primary_language="TypeScript",
            languages={"TypeScript": 25_000, "CSS": 5_000},
            package_json=json.dumps(
                {
                    "dependencies": {"react": "^18.2.0", "next": "14.2.0"},
                    "devDependencies": {"tailwindcss": "^3.4.0"},
                }
            ),
        ),
    ]

    first = analyze_github_profile("dev1", repos, taxonomy, reference_time=REF_TIME)
    second = analyze_github_profile("dev1", repos, taxonomy, reference_time=REF_TIME)

    assert first == second
    assert len(first.repos) == 2
    assert set(first.demonstrated_skills.keys()) == {
        "Python",
        "Docker",
        "FastAPI",
        "PostgreSQL",
        "SQLAlchemy",
        "TypeScript",
        "CSS3",
        "React",
        "Next.js",
        "Tailwind CSS",
    }
    assert first.commit_recency_days == 6


def test_language_based_skill_detection(taxonomy: SkillTaxonomy) -> None:
    repo = RepoAnalysisInput(
        name="polyglot",
        pushed_at="2026-11-20T00:00:00Z",
        primary_language="Go",
        languages={"Python": 10_000, "TypeScript": 5_000},
    )

    result = analyze_github_profile("dev", [repo], taxonomy, reference_time=REF_TIME)

    assert set(result.demonstrated_skills.keys()) == {"Python", "TypeScript", "Go"}
    python_ev = result.demonstrated_skills["Python"].evidence
    assert len(python_ev) == 1
    assert python_ev[0].source == "language"
    assert python_ev[0].filename is None
    assert python_ev[0].repo_name == "polyglot"


def test_readme_based_skill_detection(taxonomy: SkillTaxonomy) -> None:
    repo = RepoAnalysisInput(
        name="ml-pipeline",
        pushed_at="2026-11-29T00:00:00Z",
        readme="Uses scikit-learn, Redis caching, and GitHub Actions for CI.",
    )

    result = analyze_github_profile("dev", [repo], taxonomy, reference_time=REF_TIME)

    assert set(result.demonstrated_skills.keys()) == {
        "scikit-learn",
        "Redis",
        "GitHub Actions",
    }
    ev = result.demonstrated_skills["Redis"].evidence[0]
    assert ev.source == "readme"
    assert ev.filename == "README.md"


def test_requirements_txt_detection_and_conservative_matching(
    taxonomy: SkillTaxonomy,
) -> None:
    req_content = """
    # Core web dependencies
    fastapi>=0.110.0
    uvicorn[standard]==0.30.0
    python-dotenv==1.0.1 ; python_version >= "3.11"
    scikit_learn~=1.5.0
    psycopg2-binary>=2.9
    pytest>=8.0
    -r extra.txt
    """
    repo = RepoAnalysisInput(
        name="backend",
        pushed_at="2026-11-20T00:00:00Z",
        requirements_txt=req_content,
    )

    result = analyze_github_profile("dev", [repo], taxonomy, reference_time=REF_TIME)

    assert set(result.demonstrated_skills.keys()) == {
        "FastAPI",
        "scikit-learn",
        "PostgreSQL",
        "pytest",
    }
    # python-dotenv must not falsely infer Python from substring
    assert "Python" not in result.demonstrated_skills
    ev = result.demonstrated_skills["FastAPI"].evidence[0]
    assert ev.source == "manifest"
    assert ev.filename == "requirements.txt"


def test_package_json_detection_conservative_and_invalid_json_safe(
    taxonomy: SkillTaxonomy,
) -> None:
    valid_pkg = json.dumps(
        {
            "dependencies": {
                "react": "^18.0.0",
                "next": "^14.0.0",
                "@nestjs/core": "^10.0.0",
                "some-random-python-helper": "1.0.0",
            },
            "devDependencies": {
                "vitest": "^2.0.0",
                "typescript": "^5.5.0",
            },
        }
    )
    repos = [
        RepoAnalysisInput(
            name="app",
            pushed_at="2026-11-20T00:00:00Z",
            package_json=valid_pkg,
        ),
        RepoAnalysisInput(
            name="broken-pkg",
            pushed_at="2026-11-20T00:00:00Z",
            package_json="{invalid json",
        ),
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    assert set(result.demonstrated_skills.keys()) == {
        "React",
        "Next.js",
        "NestJS",
        "Vitest",
        "TypeScript",
    }
    assert "Python" not in result.demonstrated_skills
    ev = result.demonstrated_skills["NestJS"].evidence[0]
    assert ev.source == "manifest"
    assert ev.filename == "package.json"


def test_duplicate_skill_evidence_is_deduplicated_with_multiple_sources(
    taxonomy: SkillTaxonomy,
) -> None:
    repo = RepoAnalysisInput(
        name="fastapi-app",
        pushed_at="2026-11-25T00:00:00Z",
        primary_language="Python",
        languages={"Python": 12_000},
        readme="FastAPI and FastAPI async endpoints in Python.",
        requirements_txt="fastapi==0.115.0\nfastapi>=0.100.0\n",
    )

    result = analyze_github_profile("dev", [repo], taxonomy, reference_time=REF_TIME)

    # FastAPI appears once in demonstrated_skills despite README + requirements.txt
    assert list(result.demonstrated_skills.keys()) == ["FastAPI", "Python"]
    fastapi_skill = result.demonstrated_skills["FastAPI"]
    assert fastapi_skill.demonstrated is True
    assert {(ev.source, ev.filename) for ev in fastapi_skill.evidence} == {
        ("readme", "README.md"),
        ("manifest", "requirements.txt"),
    }


def test_recent_vs_dormant_repositories_preserve_demonstrated_skills(
    taxonomy: SkillTaxonomy,
) -> None:
    repos = [
        RepoAnalysisInput(
            name="recent-repo",
            pushed_at="2026-11-15T12:00:00Z",  # 16 days ago -> active (weight 1.0)
            languages={"Python": 5_000},
        ),
        RepoAnalysisInput(
            name="mid-active-repo",
            pushed_at="2026-09-20T12:00:00Z",  # 72 days ago -> active (weight 0.85)
            languages={"Go": 5_000},
        ),
        RepoAnalysisInput(
            name="dormant-repo",
            pushed_at="2025-01-01T12:00:00Z",  # > 365 days ago -> dormant (weight 0.20)
            languages={"Rust": 5_000},
        ),
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    # Dormant skill is still demonstrated; only recency_weight reflects dormancy
    assert result.demonstrated_skills["Python"].demonstrated is True
    assert result.demonstrated_skills["Go"].demonstrated is True
    assert result.demonstrated_skills["Rust"].demonstrated is True

    assert result.demonstrated_skills["Python"].recency_weight == 1.0
    assert result.demonstrated_skills["Go"].recency_weight == 0.85
    assert result.demonstrated_skills["Rust"].recency_weight == 0.20

    assert result.repos[0].activity_status == "active"
    assert result.repos[1].activity_status == "active"
    assert result.repos[2].activity_status == "dormant"


def test_missing_and_invalid_timestamps_handled_safely(
    taxonomy: SkillTaxonomy,
) -> None:
    repos = [
        RepoAnalysisInput(name="no-ts", pushed_at=None, languages={"Python": 100}),
        RepoAnalysisInput(name="bad-ts", pushed_at="not-a-timestamp", languages={"Go": 100}),
        RepoAnalysisInput(
            name="future-ts",
            pushed_at="2026-12-10T00:00:00Z",
            languages={"Rust": 100},
        ),
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    assert result.repos[0].activity_status == "unknown"
    assert result.repos[0].days_since_push is None
    assert result.repos[1].activity_status == "unknown"
    assert result.repos[1].days_since_push is None
    assert result.repos[2].days_since_push == 0
    assert result.repos[2].activity_status == "active"
    assert result.commit_recency_days == 0


def test_language_byte_aggregation_vs_repo_counts(taxonomy: SkillTaxonomy) -> None:
    repos = [
        RepoAnalysisInput(name="r1", languages={"Python": 500, "SQL": 1_000}),
        RepoAnalysisInput(name="r2", languages={"Python": 2_500}),
        RepoAnalysisInput(name="r3", languages={}),
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    assert result.language_distribution == {"Python": 3_000, "SQL": 1_000}


def test_missing_and_invalid_language_information(taxonomy: SkillTaxonomy) -> None:
    repos = [
        RepoAnalysisInput(name="empty-lang", primary_language=None, languages={}),
        RepoAnalysisInput(
            name="weird-bytes",
            languages={"Python": -50, "": 100, "TypeScript": 400},
        ),
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    assert result.language_distribution == {"TypeScript": 400}
    assert set(result.demonstrated_skills.keys()) == {"TypeScript"}


def test_open_issues_and_pull_request_exclusion_and_missing_fields(
    taxonomy: SkillTaxonomy,
) -> None:
    repos = [
        RepoAnalysisInput(
            name="tracker",
            issues=[
                {
                    "number": 10,
                    "title": "Fix timeout bug",
                    "state": "open",
                    "html_url": "https://github.com/dev/tracker/issues/10",
                    "labels": [{"name": "bug"}, "backend"],
                },
                {
                    "number": 11,
                    "title": "PR disguised in issues feed",
                    "state": "open",
                    "pull_request": {"url": "https://api.github.com/repos/dev/tracker/pulls/11"},
                },
                {
                    "number": 12,
                    "title": "Closed issue",
                    "state": "closed",
                },
                {
                    # Missing optional fields (no number, html_url, labels, timestamps)
                    "title": "Minimal issue",
                },
                GitHubIssue(
                    id=99,
                    number=15,
                    title="Typed issue from GitHubClient",
                    state="open",
                    html_url="https://github.com/dev/tracker/issues/15",
                    labels=["enhancement"],
                    created_at="2026-11-01T00:00:00Z",
                    updated_at=None,
                ),
            ],
        )
    ]

    result = analyze_github_profile("dev", repos, taxonomy, reference_time=REF_TIME)

    assert len(result.open_issues) == 3
    assert [issue.title for issue in result.open_issues] == [
        "Fix timeout bug",
        "Minimal issue",
        "Typed issue from GitHubClient",
    ]
    assert result.open_issues[0].labels == ("bug", "backend")
    assert result.open_issues[1].number is None
    assert result.open_issues[1].labels == ()
    assert result.repos[0].open_issue_count == 3


def test_compatibility_with_github_client_repository_model(
    taxonomy: SkillTaxonomy,
) -> None:
    client_repo = GitHubRepository(
        id=1,
        name="client-repo",
        full_name="dev/client-repo",
        owner="dev",
        description="Backend",
        html_url="https://github.com/dev/client-repo",
        language="Python",
        topics=["fastapi"],
        stargazers_count=5,
        forks_count=0,
        open_issues_count=1,
        size=100,
        is_fork=False,
        is_archived=False,
        is_disabled=False,
        default_branch="main",
        pushed_at="2026-11-28T00:00:00Z",
        updated_at="2026-11-28T00:00:00Z",
    )

    analyzer = GitHubAnalyzer(taxonomy)
    result = analyzer.analyze("dev", [client_repo], reference_time=REF_TIME)

    assert "Python" in result.demonstrated_skills
    assert result.commit_recency_days == 3


def test_invalid_active_window_raises_value_error(taxonomy: SkillTaxonomy) -> None:
    with pytest.raises(ValueError, match="active_window_days"):
        GitHubAnalyzer(taxonomy, active_window_days=0)
