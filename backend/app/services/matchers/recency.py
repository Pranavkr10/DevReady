"""Commit-activity recency scoring against job-required programming languages."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from app.services.github_analyzer import GitHubProfileAnalysis
from app.services.matchers.base import MatchTarget
from app.services.taxonomy import SkillTaxonomy


def compute_recency_bonus(
    profile: GitHubProfileAnalysis,
    job: MatchTarget,
    *,
    taxonomy: SkillTaxonomy,
    commit_timestamps_by_repo: Mapping[str, str | datetime | None] | None,
    reference_time: datetime,
    fallback_to_pushed_at: bool = True,
) -> float:
    """Score recent commit activity in programming languages required by a job.

    For each repo, an explicit latest-commit timestamp from
    ``commit_timestamps_by_repo`` wins. When none is given and
    ``fallback_to_pushed_at`` is True, the repo's GitHub ``pushed_at`` is used
    instead (the time of the last push, so a close proxy for the last commit).

    Returns 0.0 when no usable timestamp exists or the job requires no
    programming language that the developer's repos use.
    """
    if not job.required_skills or not profile.repos:
        return 0.0
    explicit_timestamps = commit_timestamps_by_repo or {}
    if not explicit_timestamps and not fallback_to_pushed_at:
        return 0.0

    programming_languages = {
        entry.canonical for entry in taxonomy.get_by_category("programming_languages")
    }
    job_required_languages = sorted(
        skill for skill in set(job.required_skills) if skill in programming_languages
    )
    if not job_required_languages:
        return 0.0

    ref_utc = _ensure_utc(reference_time)
    best_weight_by_language: dict[str, float] = {}

    for repo in profile.repos:
        commit_dt = _parse_timestamp(explicit_timestamps.get(repo.name))
        if commit_dt is None and fallback_to_pushed_at:
            commit_dt = _parse_timestamp(repo.pushed_at)
        if commit_dt is None:
            continue

        days_since_commit = max(0, (ref_utc - commit_dt).days)
        commit_weight = _commit_age_weight(days_since_commit)
        if commit_weight <= 0.0:
            continue

        repo_languages = _resolve_repo_languages(repo, taxonomy, programming_languages)
        for lang in repo_languages:
            if lang in job_required_languages:
                prev = best_weight_by_language.get(lang, 0.0)
                if commit_weight > prev:
                    best_weight_by_language[lang] = commit_weight

    if not best_weight_by_language:
        return 0.0

    total = sum(best_weight_by_language.get(lang, 0.0) for lang in job_required_languages)
    return min(1.0, total / len(job_required_languages))


def _resolve_repo_languages(
    repo,
    taxonomy: SkillTaxonomy,
    programming_languages: set[str],
) -> set[str]:
    candidates: set[str] = set()
    if repo.primary_language:
        candidates.add(repo.primary_language)
    candidates.update(repo.languages.keys())

    resolved: set[str] = set()
    for raw_lang in candidates:
        canonical = taxonomy.resolve(raw_lang)
        if canonical is not None and canonical in programming_languages:
            resolved.add(canonical)
    return resolved


def _commit_age_weight(days_since_commit: int) -> float:
    if days_since_commit <= 30:
        return 1.0
    if days_since_commit <= 90:
        return 0.85
    if days_since_commit <= 180:
        return 0.50
    if days_since_commit <= 365:
        return 0.25
    return 0.0


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_timestamp(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return _ensure_utc(parsed)
