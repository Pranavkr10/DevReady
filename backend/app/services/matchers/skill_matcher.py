"""Deterministic skill overlap and GitHub evidence matcher."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.github_analyzer import GitHubProfileAnalysis, RepoEvidence
from app.services.matchers.base import MatchTarget

REQUIRED_SKILL_WEIGHT = 1.0
PREFERRED_SKILL_WEIGHT = 0.5


@dataclass(frozen=True, slots=True)
class SkillMatchBreakdown:
    """Detailed skill overlap and missing-skill breakdown for one job."""

    overlap_score: float
    jaccard: float
    matched_skills: tuple[str, ...]
    missing_required_skills: tuple[str, ...]
    missing_preferred_skills: tuple[str, ...]
    evidence: dict[str, tuple[RepoEvidence, ...]]


def compute_skill_match(
    profile: GitHubProfileAnalysis,
    job: MatchTarget,
    *,
    required_weight: float = REQUIRED_SKILL_WEIGHT,
    preferred_weight: float = PREFERRED_SKILL_WEIGHT,
) -> SkillMatchBreakdown:
    """Compute weighted skill coverage and repo-backed evidence for a job posting.

    ``overlap_score`` is weighted coverage of the job's skills: the share of the
    job's skill weight (required x1.0, preferred x0.5 by default) that the
    developer demonstrably has. Skills the developer has beyond the job's needs
    do not lower the score.

    ``jaccard`` (|dev ∩ job| / |dev ∪ job|) is reported alongside for
    transparency. It penalizes broad profiles, so it is not used for ranking.

    Only skills with ``demonstrated=True`` and supporting GitHub evidence count
    as matched. Never fabricates evidence.
    """
    if required_weight < 0 or preferred_weight < 0:
        raise ValueError("Skill weights must be >= 0.")

    demonstrated_map = {
        name: skill.evidence
        for name, skill in profile.demonstrated_skills.items()
        if skill.demonstrated and skill.evidence
    }
    dev_skills = set(demonstrated_map.keys())

    required_set = set(job.required_skills)
    preferred_set = set(job.preferred_skills) - required_set
    job_skills = required_set | preferred_set

    total_weight = (
        len(required_set) * required_weight + len(preferred_set) * preferred_weight
    )
    if total_weight > 0:
        covered_weight = (
            len(required_set & dev_skills) * required_weight
            + len(preferred_set & dev_skills) * preferred_weight
        )
        overlap_score = covered_weight / total_weight
    else:
        overlap_score = 0.0

    union = dev_skills | job_skills
    jaccard = len(dev_skills & job_skills) / len(union) if union and job_skills else 0.0

    matched_sorted = tuple(sorted(dev_skills & job_skills))
    missing_required = tuple(sorted(required_set - dev_skills))
    missing_preferred = tuple(sorted(preferred_set - dev_skills))

    matched_evidence: dict[str, tuple[RepoEvidence, ...]] = {
        skill: demonstrated_map[skill] for skill in matched_sorted
    }

    return SkillMatchBreakdown(
        overlap_score=overlap_score,
        jaccard=jaccard,
        matched_skills=matched_sorted,
        missing_required_skills=missing_required,
        missing_preferred_skills=missing_preferred,
        evidence=matched_evidence,
    )
