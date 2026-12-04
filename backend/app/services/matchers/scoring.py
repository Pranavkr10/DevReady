"""Combined explainable job-matching scoring engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from app.services.github_analyzer import GitHubProfileAnalysis
from app.services.matchers.base import JobMatchResult, MatchTarget, ScoringWeights
from app.services.matchers.recency import compute_recency_bonus
from app.services.matchers.skill_matcher import compute_skill_match
from app.services.matchers.tfidf import TfidfMatcher, build_profile_text
from app.services.taxonomy import SkillTaxonomy


class ExplainableMatchEngine:
    """Combines skill overlap, commit recency, and TF-IDF similarity."""

    def __init__(
        self,
        *,
        taxonomy: SkillTaxonomy,
        weights: ScoringWeights | None = None,
        tfidf_matcher: TfidfMatcher | None = None,
    ) -> None:
        self._taxonomy = taxonomy
        self._weights = weights or ScoringWeights()
        self._tfidf_matcher = tfidf_matcher or TfidfMatcher()

    @property
    def weights(self) -> ScoringWeights:
        """Return configured scoring weights."""
        return self._weights

    def score_jobs(
        self,
        profile: GitHubProfileAnalysis,
        jobs: Sequence[MatchTarget],
        *,
        readme_texts: Sequence[str] | Mapping[str, str] | None = None,
        commit_timestamps_by_repo: Mapping[str, str | datetime | None] | None = None,
        reference_time: datetime | None = None,
    ) -> list[JobMatchResult]:
        """Score and rank jobs against a GitHub profile with full explanations."""
        if not jobs:
            return []

        ref_time = reference_time if reference_time is not None else datetime.now(UTC)
        profile_text = build_profile_text(profile, readme_texts=readme_texts)
        tfidf_scores = self._tfidf_matcher.score_batch(profile_text, list(jobs))

        results: list[JobMatchResult] = []
        for job, tfidf_sim in zip(jobs, tfidf_scores, strict=True):
            skill_breakdown = compute_skill_match(profile, job)
            recency_bonus = compute_recency_bonus(
                profile,
                job,
                taxonomy=self._taxonomy,
                commit_timestamps_by_repo=commit_timestamps_by_repo,
                reference_time=ref_time,
            )

            raw_score = 100.0 * (
                self._weights.overlap * skill_breakdown.overlap_score
                + self._weights.recency * recency_bonus
                + self._weights.tfidf * tfidf_sim
            )
            clamped_score = round(max(0.0, min(100.0, raw_score)), 2)

            results.append(
                JobMatchResult(
                    job=job,
                    match_score=clamped_score,
                    overlap_score=round(skill_breakdown.overlap_score, 4),
                    jaccard=round(skill_breakdown.jaccard, 4),
                    recency_bonus=round(recency_bonus, 4),
                    tfidf_similarity=round(tfidf_sim, 4),
                    matched_skills=skill_breakdown.matched_skills,
                    missing_required_skills=skill_breakdown.missing_required_skills,
                    missing_preferred_skills=skill_breakdown.missing_preferred_skills,
                    evidence=skill_breakdown.evidence,
                )
            )

        results.sort(
            key=lambda r: (-r.match_score, -r.overlap_score, r.job.title.lower())
        )
        return results
