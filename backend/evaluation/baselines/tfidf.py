"""The current production matcher (skill overlap + recency + TF-IDF), frozen as a baseline.

Until step 5.4.5 this wraps the engine in ``app.services.matchers``. When 5.4.5
removes TF-IDF from the application, the engine code moves into this package
unchanged, so the baseline keeps producing the same rankings.

Fixed settings (recorded in every evaluation report by ``baseline_config``):

- Score: ``100 x (0.65 overlap + 0.20 recency + 0.15 tfidf)``. The weights
  are fixed here rather than read from settings, so an environment variable
  cannot change the baseline.
- Reference time: the corpus's ``exported_at``, so recency does not drift.
- TF-IDF documents: ``description_clean`` of every corpus job; the vectorizer
  is fitted on the whole frozen corpus (IDF depends on the corpus).
- Profile text: demonstrated skills, repository languages and READMEs
  (``build_profile_text``).
- Similarity: cosine, clipped to [0, 1]; a job with an empty description
  scores 0.
- Vectorizer: ``TFIDF_VECTORIZER_SETTINGS``. A test checks that the runtime
  vectorizer uses exactly these values, including the scikit-learn defaults the
  baseline relies on, so neither a code change nor a library default change
  goes unnoticed.
"""

from __future__ import annotations

from typing import Any

import sklearn

from app.services.github_analyzer import RepoAnalysisInput, analyze_github_profile
from app.services.matchers.base import MatchTarget, ScoringWeights
from app.services.matchers.scoring import ExplainableMatchEngine
from app.services.matchers.tfidf import TfidfMatcher
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy
from evaluation.dataset import Corpus, EvalProfile

V1_WEIGHTS = ScoringWeights(overlap=0.65, recency=0.20, tfidf=0.15)

TFIDF_VECTORIZER_SETTINGS: dict[str, Any] = {
    # Set explicitly by the matcher.
    "stop_words": "english",
    "lowercase": True,
    "token_pattern": r"(?u)\b\w[\w+#.-]*\b",
    # scikit-learn defaults the baseline relies on.
    "analyzer": "word",
    "ngram_range": (1, 1),
    "min_df": 1,
    "max_df": 1.0,
    "max_features": None,
    "binary": False,
    "strip_accents": None,
    "norm": "l2",
    "use_idf": True,
    "smooth_idf": True,
    "sublinear_tf": False,
}


def baseline_config() -> dict[str, Any]:
    """The baseline's fixed configuration, JSON-ready, for evaluation reports."""
    return {
        "weights": {
            "overlap": V1_WEIGHTS.overlap,
            "recency": V1_WEIGHTS.recency,
            "tfidf": V1_WEIGHTS.tfidf,
        },
        "vectorizer": {
            key: list(value) if isinstance(value, tuple) else value
            for key, value in TFIDF_VECTORIZER_SETTINGS.items()
        },
        "documents": "description_clean of every corpus job",
        "reference_time": "corpus exported_at",
        "scikit_learn_version": sklearn.__version__,
    }


class TfidfBaselineRanker:
    """Ranks the frozen corpus exactly as POST /analyses/match v1 would score it."""

    name = "tfidf_v1"

    def __init__(self, taxonomy: SkillTaxonomy | None = None) -> None:
        self._taxonomy = taxonomy or SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)

    def config(self) -> dict[str, Any]:
        return {**baseline_config(), "taxonomy_version": self._taxonomy.version}

    def rank(self, profile: EvalProfile, corpus: Corpus) -> list[str]:
        request = profile.request
        repo_inputs = [
            RepoAnalysisInput(
                name=repo.name,
                pushed_at=repo.pushed_at,
                primary_language=repo.primary_language,
                languages=repo.languages,
                readme=repo.readme,
                requirements_txt=repo.requirements_txt,
                package_json=repo.package_json,
                issues=repo.issues,
            )
            for repo in request.repositories
        ]
        readme_texts = {repo.name: repo.readme for repo in request.repositories if repo.readme}
        commit_timestamps = {
            repo.name: repo.latest_commit_at
            for repo in request.repositories
            if repo.latest_commit_at
        }
        reference_time = corpus.exported_at
        analysis = analyze_github_profile(
            request.username, repo_inputs, self._taxonomy, reference_time=reference_time
        )
        targets = [
            MatchTarget(
                job_id=job.job_id,
                title=job.title,
                company=job.company,
                url=job.url,
                description_clean=job.description_clean,
                required_skills=job.required_skills,
                preferred_skills=job.preferred_skills,
                location=job.location,
                is_remote=job.is_remote,
            )
            for job in corpus.jobs
        ]
        engine = ExplainableMatchEngine(
            taxonomy=self._taxonomy, weights=V1_WEIGHTS, tfidf_matcher=TfidfMatcher()
        )
        ranked = engine.score_jobs(
            analysis,
            targets,
            readme_texts=readme_texts,
            commit_timestamps_by_repo=commit_timestamps,
            reference_time=reference_time,
        )
        return [result.job.job_id for result in ranked]
