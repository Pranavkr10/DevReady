"""Which stored jobs are matchable: one rule for every consumer.

Used by the evaluation corpus export, ``embed-jobs`` and (step 5.4.5) the
matcher. A job is matchable when it is

- active (``is_expired = false``);
- normalized by the current code and taxonomy (``normalization_version`` and
  ``taxonomy_version`` equal the current ones), so its skills are what the
  current code would extract;
- has at least one required or preferred skill.

The version filters are also offered as SQL conditions. The skills check stays
in Python: the skill lists are JSON, and an "empty JSON array" test is not
portable between PostgreSQL and SQLite.
"""

from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy import ColumnElement

from app.models.job import JobPosting


class JobLike(Protocol):
    is_expired: bool
    normalization_version: int
    taxonomy_version: str | None
    required_skills: Any
    preferred_skills: Any


def has_current_versions(
    job: JobLike, *, normalization_version: int, taxonomy_version: str
) -> bool:
    return (
        job.normalization_version == normalization_version
        and job.taxonomy_version == taxonomy_version
    )


def has_skills(job: JobLike) -> bool:
    return bool(job.required_skills) or bool(job.preferred_skills)


def is_matchable(job: JobLike, *, normalization_version: int, taxonomy_version: str) -> bool:
    return (
        not job.is_expired
        and has_current_versions(
            job, normalization_version=normalization_version, taxonomy_version=taxonomy_version
        )
        and has_skills(job)
    )


def current_version_filters(
    *, normalization_version: int, taxonomy_version: str
) -> list[ColumnElement[bool]]:
    """SQL conditions for "active and current versions" (skills are checked in Python)."""
    return [
        JobPosting.is_expired.is_(False),
        JobPosting.normalization_version == normalization_version,
        JobPosting.taxonomy_version == taxonomy_version,
    ]
