"""Ranking metrics for graded relevance labels (0 = not relevant, 1 = partial, 2 = relevant).

Conventions, used the same way for every system so results are comparable:

- A job that appears in a ranking but has no label counts as not relevant.
  ``label_coverage_at_k`` reports how much of the top k was labelled, so a
  system is never rewarded or penalised silently for retrieving unlabelled jobs.
- Precision@k divides by k even when fewer than k jobs were ranked.
- Recall@k is *pooled* recall: the denominator is the number of labelled
  relevant jobs for the profile, not every relevant job in the corpus.
- NDCG@k uses gain ``2**rel - 1`` and ``log2(rank + 1)`` discounting; the ideal
  ranking is built from all labels of the profile.
- A metric that is undefined for a profile (no relevant labels, empty ranking)
  is ``None`` and is left out of the mean; ``n_profiles`` says how many counted.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

LABEL_VALUES: tuple[int, ...] = (0, 1, 2)
LENIENT_THRESHOLD = 1  # partial or relevant
STRICT_THRESHOLD = 2  # relevant only


def _validate_k(k: int) -> None:
    if k < 1:
        raise ValueError("k must be >= 1.")


def _top_k(ranked: Sequence[str], k: int) -> Sequence[str]:
    _validate_k(k)
    if len(set(ranked)) != len(ranked):
        raise ValueError("A ranking must not contain the same job twice.")
    return ranked[:k]


def precision_at_k(
    ranked: Sequence[str],
    labels: Mapping[str, int],
    k: int,
    *,
    threshold: int = LENIENT_THRESHOLD,
) -> float:
    """Share of the top k that is relevant (label >= threshold)."""
    top = _top_k(ranked, k)
    hits = sum(1 for job_id in top if labels.get(job_id, 0) >= threshold)
    return hits / k


def recall_at_k(
    ranked: Sequence[str],
    labels: Mapping[str, int],
    k: int,
    *,
    threshold: int = LENIENT_THRESHOLD,
) -> float | None:
    """Share of the labelled relevant jobs found in the top k; None if there are none."""
    top = _top_k(ranked, k)
    relevant = {job_id for job_id, rel in labels.items() if rel >= threshold}
    if not relevant:
        return None
    return sum(1 for job_id in top if job_id in relevant) / len(relevant)


def _dcg(gains: Sequence[int]) -> float:
    return sum((2**rel - 1) / math.log2(index + 2) for index, rel in enumerate(gains))


def ndcg_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int) -> float | None:
    """Normalized discounted cumulative gain at k; None when no label is above 0."""
    top = _top_k(ranked, k)
    ideal = sorted(labels.values(), reverse=True)[:k]
    ideal_dcg = _dcg(ideal)
    if ideal_dcg == 0:
        return None
    return _dcg([labels.get(job_id, 0) for job_id in top]) / ideal_dcg


def label_coverage_at_k(ranked: Sequence[str], labels: Mapping[str, int], k: int) -> float | None:
    """Share of the (up to k) ranked jobs that carry a label; None for an empty ranking."""
    top = _top_k(ranked, k)
    if not top:
        return None
    return sum(1 for job_id in top if job_id in labels) / len(top)


@dataclass(frozen=True, slots=True)
class ProfileMetrics:
    """All reported metrics of one system for one profile."""

    profile_id: str
    p_at_5: float
    p_at_10: float
    p_at_5_strict: float
    p_at_10_strict: float
    recall_at_10: float | None
    ndcg_at_10: float | None
    coverage_at_10: float | None
    n_labelled: int
    n_relevant: int

    def as_dict(self) -> dict[str, float | int | str | None]:
        return {
            "profile_id": self.profile_id,
            "p_at_5": self.p_at_5,
            "p_at_10": self.p_at_10,
            "p_at_5_strict": self.p_at_5_strict,
            "p_at_10_strict": self.p_at_10_strict,
            "recall_at_10": self.recall_at_10,
            "ndcg_at_10": self.ndcg_at_10,
            "coverage_at_10": self.coverage_at_10,
            "n_labelled": self.n_labelled,
            "n_relevant": self.n_relevant,
        }


METRIC_NAMES: tuple[str, ...] = (
    "p_at_5",
    "p_at_10",
    "p_at_5_strict",
    "p_at_10_strict",
    "recall_at_10",
    "ndcg_at_10",
    "coverage_at_10",
)


def evaluate_profile(
    profile_id: str, ranked: Sequence[str], labels: Mapping[str, int]
) -> ProfileMetrics:
    """Compute every reported metric for one profile's ranking."""
    for job_id, rel in labels.items():
        if rel not in LABEL_VALUES:
            raise ValueError(f"Label {rel!r} for job {job_id!r} is not one of {LABEL_VALUES}.")
    return ProfileMetrics(
        profile_id=profile_id,
        p_at_5=precision_at_k(ranked, labels, 5),
        p_at_10=precision_at_k(ranked, labels, 10),
        p_at_5_strict=precision_at_k(ranked, labels, 5, threshold=STRICT_THRESHOLD),
        p_at_10_strict=precision_at_k(ranked, labels, 10, threshold=STRICT_THRESHOLD),
        recall_at_10=recall_at_k(ranked, labels, 10),
        ndcg_at_10=ndcg_at_k(ranked, labels, 10),
        coverage_at_10=label_coverage_at_k(ranked, labels, 10),
        n_labelled=len(labels),
        n_relevant=sum(1 for rel in labels.values() if rel >= LENIENT_THRESHOLD),
    )


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """Mean of one metric over profiles, with a bootstrap confidence interval."""

    mean: float | None
    ci_low: float | None
    ci_high: float | None
    n_profiles: int


def bootstrap_mean_ci(
    values: Sequence[float],
    *,
    n_resamples: int = 2000,
    confidence: float = 0.95,
    seed: int = 0,
) -> MetricSummary:
    """Mean and percentile bootstrap interval over profiles (deterministic for a seed)."""
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1.")
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1.")
    n = len(values)
    if n == 0:
        return MetricSummary(mean=None, ci_low=None, ci_high=None, n_profiles=0)
    mean = sum(values) / n
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(n_resamples))
    tail = (1 - confidence) / 2
    low_index = int(math.floor(tail * (n_resamples - 1)))
    high_index = int(math.ceil((1 - tail) * (n_resamples - 1)))
    return MetricSummary(
        mean=mean, ci_low=means[low_index], ci_high=means[high_index], n_profiles=n
    )


def summarize(per_profile: Sequence[ProfileMetrics], *, seed: int = 0) -> dict[str, MetricSummary]:
    """Mean and bootstrap CI for every metric, skipping profiles where it is undefined."""
    summary: dict[str, MetricSummary] = {}
    for name in METRIC_NAMES:
        values = [v for m in per_profile if (v := getattr(m, name)) is not None]
        summary[name] = bootstrap_mean_ci(values, seed=seed)
    return summary


def quadratic_weighted_kappa(
    first: Sequence[int], second: Sequence[int], *, categories: Sequence[int] = LABEL_VALUES
) -> float | None:
    """Cohen's kappa with quadratic weights between two label passes on the same pairs.

    Returns None when agreement by chance is total (for example, every label in
    both passes is the same value), where kappa is undefined.
    """
    if len(first) != len(second):
        raise ValueError("Both passes must label the same pairs.")
    if not first:
        return None
    index = {c: i for i, c in enumerate(categories)}
    for value in (*first, *second):
        if value not in index:
            raise ValueError(f"Label {value!r} is not one of {tuple(categories)}.")
    size = len(categories)
    n = len(first)
    observed = [[0.0] * size for _ in range(size)]
    for a, b in zip(first, second, strict=True):
        observed[index[a]][index[b]] += 1
    row = [sum(observed[i]) for i in range(size)]
    col = [sum(observed[i][j] for i in range(size)) for j in range(size)]
    max_distance = (size - 1) ** 2
    num = 0.0
    den = 0.0
    for i in range(size):
        for j in range(size):
            weight = (i - j) ** 2 / max_distance
            num += weight * observed[i][j]
            den += weight * row[i] * col[j] / n
    if den == 0:
        return None
    return 1 - num / den
