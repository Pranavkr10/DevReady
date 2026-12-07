"""TF-IDF cosine similarity matcher built on scikit-learn."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.services.github_analyzer import GitHubProfileAnalysis
from app.services.matchers.base import MatchTarget


def build_profile_text(
    profile: GitHubProfileAnalysis,
    *,
    readme_texts: Sequence[str] | Mapping[str, str] | None = None,
) -> str:
    """Construct normalized profile text from READMEs, skills, and languages."""
    parts: list[str] = []

    if profile.demonstrated_skills:
        parts.append(" ".join(sorted(profile.demonstrated_skills.keys())))

    language_names: set[str] = set(profile.language_distribution.keys())
    for repo in profile.repos:
        if repo.primary_language:
            language_names.add(repo.primary_language)
        language_names.update(repo.languages.keys())
    if language_names:
        parts.append(" ".join(sorted(language_names)))

    if isinstance(readme_texts, Mapping):
        for repo_name in sorted(readme_texts.keys()):
            text = readme_texts[repo_name]
            if text and text.strip():
                parts.append(text.strip())
    elif readme_texts is not None:
        for text in readme_texts:
            if text and text.strip():
                parts.append(text.strip())

    return "\n".join(parts).strip()


@dataclass(slots=True)
class _CachedCorpus:
    signature: tuple[tuple[str, str], ...]
    vectorizer: TfidfVectorizer
    job_matrix: csr_matrix


class TfidfMatcher:
    """Computes cosine similarity using a cached scikit-learn TfidfVectorizer."""

    def __init__(self) -> None:
        self._cached_corpus: _CachedCorpus | None = None

    def score_batch(
        self,
        profile_text: str,
        jobs: Sequence[MatchTarget],
    ) -> list[float]:
        """Compute cosine similarity for a profile against multiple jobs.

        Reuses the fitted TfidfVectorizer and job matrix whenever the job corpus
        signature matches the previous call.
        """
        if not jobs:
            return []

        if not profile_text or not profile_text.strip():
            return [0.0 for _ in jobs]

        non_empty_indices = {
            idx
            for idx, job in enumerate(jobs)
            if job.description_clean and job.description_clean.strip()
        }
        if not non_empty_indices:
            return [0.0 for _ in jobs]

        signature = tuple((job.job_id, job.description_clean) for job in jobs)
        cached = self._cached_corpus
        if cached is None or cached.signature != signature:
            corpus_docs = [job.description_clean or "" for job in jobs]
            vectorizer = TfidfVectorizer(
                stop_words="english",
                lowercase=True,
                token_pattern=r"(?u)\b\w[\w+#.-]*\b",
            )
            try:
                job_matrix = vectorizer.fit_transform(corpus_docs)
            except ValueError:
                return [0.0 for _ in jobs]

            cached = _CachedCorpus(
                signature=signature,
                vectorizer=vectorizer,
                job_matrix=job_matrix,
            )
            self._cached_corpus = cached

        profile_vec = cached.vectorizer.transform([profile_text])
        if profile_vec.nnz == 0:
            return [0.0 for _ in jobs]

        similarities = cosine_similarity(profile_vec, cached.job_matrix)[0]
        scores: list[float] = []
        for idx, sim in enumerate(similarities):
            if idx not in non_empty_indices:
                scores.append(0.0)
            else:
                scores.append(float(max(0.0, min(1.0, sim))))
        return scores

    def similarity(self, profile_text: str, job_description: str) -> float:
        """Compute TF-IDF cosine similarity between one profile text and one job."""
        if not profile_text or not profile_text.strip():
            return 0.0
        if not job_description or not job_description.strip():
            return 0.0

        target = MatchTarget(
            job_id="__single__",
            title="",
            company="",
            url="",
            description_clean=job_description,
        )
        return self.score_batch(profile_text, [target])[0]
