"""Pure, deterministic GitHub repository and profile analysis service."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from app.clients.github_client import (
    GitHubIssue,
    GitHubRepository,
    GitHubRepositoryDetails,
)
from app.services.skill_extractor import extract_skills
from app.services.taxonomy import SkillTaxonomy

EvidenceSource = Literal["language", "readme", "manifest"]
ActivityStatus = Literal["active", "dormant", "unknown"]

ACTIVE_WINDOW_DAYS = 90
_REQUIREMENT_SPLIT_RE = re.compile(r"(?:===|==|!=|<=|>=|~=|<|>|@)")

# Conservative explicit mappings for well-known ecosystem packages.
_NPM_PACKAGE_MAP: dict[str, str] = {
    "react": "React",
    "react-dom": "React",
    "next": "Next.js",
    "@nestjs/core": "NestJS",
    "@nestjs/common": "NestJS",
    "vue": "Vue.js",
    "nuxt": "Nuxt.js",
    "@angular/core": "Angular",
    "svelte": "Svelte",
    "@sveltejs/kit": "Svelte",
    "tailwindcss": "Tailwind CSS",
    "redux": "Redux",
    "@reduxjs/toolkit": "Redux",
    "express": "Express.js",
    "typescript": "TypeScript",
    "jest": "Jest",
    "vitest": "Vitest",
    "playwright": "Playwright",
    "@playwright/test": "Playwright",
    "cypress": "Cypress",
    "graphql": "GraphQL",
}

_PYPI_PACKAGE_MAP: dict[str, str] = {
    "fastapi": "FastAPI",
    "django": "Django",
    "djangorestframework": "Django",
    "flask": "Flask",
    "sqlalchemy": "SQLAlchemy",
    "pytest": "pytest",
    "torch": "PyTorch",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "keras": "TensorFlow",
    "scikit-learn": "scikit-learn",
    "sklearn": "scikit-learn",
    "transformers": "Hugging Face Transformers",
    "sentence-transformers": "Hugging Face Transformers",
    "langchain": "LangChain",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "xgboost": "XGBoost",
    "lightgbm": "LightGBM",
    "redis": "Redis",
    "psycopg2": "PostgreSQL",
    "psycopg2-binary": "PostgreSQL",
    "psycopg": "PostgreSQL",
    "asyncpg": "PostgreSQL",
    "pymongo": "MongoDB",
    "opencv-python": "Computer Vision",
    "opencv-python-headless": "Computer Vision",
    "pyspark": "Apache Spark",
    "apache-airflow": "Apache Airflow",
    "dbt-core": "dbt",
    "playwright": "Playwright",
    "selenium": "Selenium",
}


@dataclass(frozen=True, slots=True)
class RepoAnalysisInput:
    """Pure input container representing all pre-fetched data for one repository."""

    name: str
    pushed_at: str | None = None
    primary_language: str | None = None
    languages: Mapping[str, int] = field(default_factory=dict)
    readme: str | None = None
    requirements_txt: str | None = None
    package_json: str | None = None
    issues: Sequence[GitHubIssue | Mapping[str, Any]] = field(default_factory=tuple)

    @classmethod
    def from_github_models(
        cls,
        repo: GitHubRepository,
        details: GitHubRepositoryDetails | None = None,
        *,
        languages: Mapping[str, int] | None = None,
        requirements_txt: str | None = None,
        package_json: str | None = None,
    ) -> RepoAnalysisInput:
        """Build a RepoAnalysisInput cleanly from GitHubClient dataclasses."""
        return cls(
            name=repo.name,
            pushed_at=repo.pushed_at,
            primary_language=repo.language,
            languages=dict(languages or {}),
            readme=details.readme if details is not None else None,
            requirements_txt=requirements_txt,
            package_json=package_json,
            issues=tuple(details.open_issues) if details is not None else (),
        )


@dataclass(frozen=True, slots=True)
class IssueSummary:
    """Structured open issue summary (excluding pull requests)."""

    repo_name: str
    number: int | None
    title: str
    state: str
    html_url: str | None
    labels: tuple[str, ...]
    created_at: str | None
    updated_at: str | None


@dataclass(frozen=True, slots=True)
class RepoEvidence:
    """Traceable repository evidence explaining how a skill was demonstrated."""

    repo_name: str
    source: EvidenceSource
    filename: str | None
    pushed_at: str | None
    days_since_push: int | None
    activity_status: ActivityStatus
    activity_weight: float


@dataclass(frozen=True, slots=True)
class DemonstratedSkill:
    """Canonical demonstrated skill with binary demonstration separated from recency."""

    skill: str
    demonstrated: bool
    recency_weight: float
    evidence: tuple[RepoEvidence, ...]


@dataclass(frozen=True, slots=True)
class RepoSummary:
    """Per-repository analysis summary."""

    name: str
    pushed_at: str | None
    days_since_push: int | None
    activity_status: ActivityStatus
    activity_weight: float
    primary_language: str | None
    languages: dict[str, int]
    detected_skills: tuple[str, ...]
    evidence: tuple[RepoEvidence, ...]
    open_issue_count: int


@dataclass(frozen=True, slots=True)
class GitHubProfileAnalysis:
    """Complete deterministic analysis of a developer's GitHub repositories."""

    username: str
    repos: tuple[RepoSummary, ...]
    demonstrated_skills: dict[str, DemonstratedSkill]
    language_distribution: dict[str, int]
    commit_recency_days: int | None
    open_issues: tuple[IssueSummary, ...]


class GitHubAnalyzer:
    """Pure, deterministic analyzer converting pre-fetched GitHub data into insights."""

    def __init__(
        self,
        taxonomy: SkillTaxonomy,
        *,
        active_window_days: int = ACTIVE_WINDOW_DAYS,
    ) -> None:
        if active_window_days < 1:
            raise ValueError("active_window_days must be >= 1.")
        self._taxonomy = taxonomy
        self._active_window_days = active_window_days

    def analyze(
        self,
        username: str,
        repositories: Sequence[RepoAnalysisInput | GitHubRepository],
        *,
        reference_time: datetime,
    ) -> GitHubProfileAnalysis:
        """Analyze repositories deterministically using an injected reference_time."""
        ref_utc = _ensure_utc(reference_time)
        repo_inputs = [
            item
            if isinstance(item, RepoAnalysisInput)
            else RepoAnalysisInput.from_github_models(item)
            for item in repositories
        ]

        repo_summaries: list[RepoSummary] = []
        skill_evidence_map: dict[str, list[RepoEvidence]] = {}
        language_totals: dict[str, int] = {}
        all_open_issues: list[IssueSummary] = []
        recency_candidates: list[int] = []

        for repo in repo_inputs:
            days_since_push, status, weight = _compute_activity_metrics(
                repo.pushed_at,
                ref_utc,
                active_window_days=self._active_window_days,
            )
            if days_since_push is not None:
                recency_candidates.append(days_since_push)

            sanitized_languages = _sanitize_language_bytes(repo.languages)
            for lang, byte_count in sanitized_languages.items():
                language_totals[lang] = language_totals.get(lang, 0) + byte_count

            repo_issues = _extract_open_issues(repo.name, repo.issues)
            all_open_issues.extend(repo_issues)

            per_repo_skill_evidence = self._detect_repo_skills(
                repo=repo,
                sanitized_languages=sanitized_languages,
                days_since_push=days_since_push,
                activity_status=status,
                activity_weight=weight,
            )

            repo_evidence_list: list[RepoEvidence] = []
            seen_repo_evidence: set[tuple[str, str, str | None]] = set()
            for skill_name, ev in per_repo_skill_evidence:
                skill_evidence_map.setdefault(skill_name, []).append(ev)
                ev_key = (ev.repo_name, ev.source, ev.filename)
                if ev_key not in seen_repo_evidence:
                    seen_repo_evidence.add(ev_key)
                    repo_evidence_list.append(ev)

            detected_skill_names = tuple(sorted({skill for skill, _ in per_repo_skill_evidence}))
            repo_summaries.append(
                RepoSummary(
                    name=repo.name,
                    pushed_at=repo.pushed_at,
                    days_since_push=days_since_push,
                    activity_status=status,
                    activity_weight=weight,
                    primary_language=repo.primary_language,
                    languages=sanitized_languages,
                    detected_skills=detected_skill_names,
                    evidence=tuple(repo_evidence_list),
                    open_issue_count=len(repo_issues),
                )
            )

        demonstrated_skills: dict[str, DemonstratedSkill] = {}
        for skill_name in sorted(skill_evidence_map):
            deduped_evidence = _deduplicate_evidence(skill_evidence_map[skill_name])
            max_recency_weight = max(ev.activity_weight for ev in deduped_evidence)
            demonstrated_skills[skill_name] = DemonstratedSkill(
                skill=skill_name,
                demonstrated=True,
                recency_weight=max_recency_weight,
                evidence=deduped_evidence,
            )

        sorted_language_distribution = dict(
            sorted(
                language_totals.items(),
                key=lambda item: (-item[1], item[0].lower()),
            )
        )

        # Derived from repository pushed_at timestamps, not exact latest commit timestamps.
        commit_recency_days = min(recency_candidates) if recency_candidates else None

        return GitHubProfileAnalysis(
            username=username,
            repos=tuple(repo_summaries),
            demonstrated_skills=demonstrated_skills,
            language_distribution=sorted_language_distribution,
            commit_recency_days=commit_recency_days,
            open_issues=tuple(all_open_issues),
        )

    def _detect_repo_skills(
        self,
        *,
        repo: RepoAnalysisInput,
        sanitized_languages: dict[str, int],
        days_since_push: int | None,
        activity_status: ActivityStatus,
        activity_weight: float,
    ) -> list[tuple[str, RepoEvidence]]:
        detections: list[tuple[str, RepoEvidence]] = []

        def make_evidence(
            source: EvidenceSource,
            filename: str | None,
        ) -> RepoEvidence:
            return RepoEvidence(
                repo_name=repo.name,
                source=source,
                filename=filename,
                pushed_at=repo.pushed_at,
                days_since_push=days_since_push,
                activity_status=activity_status,
                activity_weight=activity_weight,
            )

        # 1. Language-based skill detection (language byte keys + primary_language fallback)
        language_candidates: list[str] = list(sanitized_languages.keys())
        if repo.primary_language and repo.primary_language not in sanitized_languages:
            language_candidates.append(repo.primary_language)

        lang_evidence = make_evidence("language", None)
        for lang in language_candidates:
            canonical = self._taxonomy.resolve(lang)
            if canonical is not None:
                detections.append((canonical, lang_evidence))

        # 2. README-based skill detection
        if repo.readme:
            readme_evidence = make_evidence("readme", "README.md")
            for canonical in sorted(extract_skills(repo.readme, self._taxonomy)):
                detections.append((canonical, readme_evidence))

        # 3. requirements.txt manifest detection
        if repo.requirements_txt:
            req_evidence = make_evidence("manifest", "requirements.txt")
            for canonical in self._parse_requirements_txt(repo.requirements_txt):
                detections.append((canonical, req_evidence))

        # 4. package.json manifest detection
        if repo.package_json:
            pkg_evidence = make_evidence("manifest", "package.json")
            for canonical in self._parse_package_json(repo.package_json):
                detections.append((canonical, pkg_evidence))

        return detections

    def _parse_requirements_txt(self, content: str) -> set[str]:
        """Conservatively extract canonical skills from requirements.txt lines."""
        matched: set[str] = set()
        for raw_line in content.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or line.startswith(("-", "--")):
                continue

            # Strip environment markers and extras before extracting package name.
            line = line.split(";", 1)[0].strip()
            pkg_part = _REQUIREMENT_SPLIT_RE.split(line, maxsplit=1)[0].strip()
            pkg_name = pkg_part.split("[", 1)[0].strip().lower()
            if not pkg_name:
                continue

            normalized_pkg = pkg_name.replace("_", "-")
            canonical = self._resolve_mapped_skill(
                _PYPI_PACKAGE_MAP.get(normalized_pkg) or _PYPI_PACKAGE_MAP.get(pkg_name)
            )
            if canonical is None:
                canonical = self._taxonomy.resolve(normalized_pkg) or self._taxonomy.resolve(
                    pkg_name
                )
            if canonical is not None:
                matched.add(canonical)
        return matched

    def _parse_package_json(self, content: str) -> set[str]:
        """Conservatively extract canonical skills from known npm packages in package.json."""
        try:
            payload = json.loads(content)
        except (ValueError, TypeError):
            return set()

        if not isinstance(payload, dict):
            return set()

        matched: set[str] = set()
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            deps = payload.get(section)
            if not isinstance(deps, dict):
                continue
            for pkg_name in deps:
                if not isinstance(pkg_name, str):
                    continue
                mapped_target = _NPM_PACKAGE_MAP.get(pkg_name.strip().lower())
                canonical = self._resolve_mapped_skill(mapped_target)
                if canonical is not None:
                    matched.add(canonical)
        return matched

    def _resolve_mapped_skill(self, target: str | None) -> str | None:
        if target is None:
            return None
        return self._taxonomy.resolve(target)


def analyze_github_profile(
    username: str,
    repositories: Sequence[RepoAnalysisInput | GitHubRepository],
    taxonomy: SkillTaxonomy,
    *,
    reference_time: datetime,
    active_window_days: int = ACTIVE_WINDOW_DAYS,
) -> GitHubProfileAnalysis:
    """Analyze pre-fetched GitHub repository data into a GitHubProfileAnalysis."""
    analyzer = GitHubAnalyzer(taxonomy, active_window_days=active_window_days)
    return analyzer.analyze(username, repositories, reference_time=reference_time)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso_timestamp(timestamp: str | None) -> datetime | None:
    if not timestamp or not isinstance(timestamp, str):
        return None
    cleaned = timestamp.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return _ensure_utc(parsed)


def _compute_activity_metrics(
    pushed_at: str | None,
    reference_time: datetime,
    *,
    active_window_days: int,
) -> tuple[int | None, ActivityStatus, float]:
    parsed = _parse_iso_timestamp(pushed_at)
    if parsed is None:
        return None, "unknown", 0.30

    days = max(0, (reference_time - parsed).days)
    if days <= active_window_days:
        status: ActivityStatus = "active"
        weight = 1.0 if days <= 30 else 0.85
    else:
        status = "dormant"
        weight = 0.45 if days <= 365 else 0.20
    return days, status, weight


def _sanitize_language_bytes(languages: Mapping[str, int] | None) -> dict[str, int]:
    if not languages:
        return {}
    sanitized: dict[str, int] = {}
    for lang, raw_bytes in languages.items():
        if not isinstance(lang, str) or not lang.strip():
            continue
        if isinstance(raw_bytes, bool) or not isinstance(raw_bytes, int):
            continue
        if raw_bytes < 0:
            continue
        name = lang.strip()
        sanitized[name] = sanitized.get(name, 0) + raw_bytes
    return sanitized


def _extract_open_issues(
    repo_name: str,
    issues: Sequence[GitHubIssue | Mapping[str, Any]] | None,
) -> list[IssueSummary]:
    if not issues:
        return []

    summaries: list[IssueSummary] = []
    for item in issues:
        if isinstance(item, GitHubIssue):
            if item.state.lower() != "open":
                continue
            summaries.append(
                IssueSummary(
                    repo_name=repo_name,
                    number=item.number,
                    title=item.title,
                    state=item.state,
                    html_url=item.html_url or None,
                    labels=tuple(item.labels),
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                )
            )
            continue

        if not isinstance(item, Mapping):
            continue
        # GitHub's /issues endpoint includes pull requests with a "pull_request" key.
        if "pull_request" in item or item.get("is_pull_request") is True:
            continue

        state = str(item.get("state") or "open").strip().lower()
        if state != "open":
            continue

        raw_number = item.get("number")
        number = (
            raw_number if isinstance(raw_number, int) and not isinstance(raw_number, bool) else None
        )
        raw_labels = item.get("labels") or ()
        labels = tuple(
            str(label["name"]) if isinstance(label, Mapping) and "name" in label else str(label)
            for label in raw_labels
            if (isinstance(label, Mapping) and label.get("name")) or isinstance(label, str)
        )
        summaries.append(
            IssueSummary(
                repo_name=repo_name,
                number=number,
                title=str(item.get("title") or "").strip(),
                state=state,
                html_url=str(item["html_url"]) if item.get("html_url") else None,
                labels=labels,
                created_at=item.get("created_at")
                if isinstance(item.get("created_at"), str)
                else None,
                updated_at=item.get("updated_at")
                if isinstance(item.get("updated_at"), str)
                else None,
            )
        )

    return summaries


def _deduplicate_evidence(evidence_list: list[RepoEvidence]) -> tuple[RepoEvidence, ...]:
    unique: dict[tuple[str, str, str | None], RepoEvidence] = {}
    for ev in evidence_list:
        key = (ev.repo_name, ev.source, ev.filename)
        if key not in unique:
            unique[key] = ev
    return tuple(
        sorted(
            unique.values(),
            key=lambda ev: (ev.repo_name.lower(), ev.source, ev.filename or ""),
        )
    )
