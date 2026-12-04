"""Explainable job-matching strategies."""

from app.services.matchers.base import (
    JobMatcher,
    JobMatchResult,
    MatchTarget,
    ScoringWeights,
)
from app.services.matchers.recency import compute_recency_bonus
from app.services.matchers.scoring import ExplainableMatchEngine
from app.services.matchers.skill_matcher import (
    SkillMatchBreakdown,
    compute_skill_match,
)
from app.services.matchers.tfidf import TfidfMatcher, build_profile_text

__all__ = [
    "ExplainableMatchEngine",
    "JobMatchResult",
    "JobMatcher",
    "MatchTarget",
    "ScoringWeights",
    "SkillMatchBreakdown",
    "TfidfMatcher",
    "build_profile_text",
    "compute_recency_bonus",
    "compute_skill_match",
]
