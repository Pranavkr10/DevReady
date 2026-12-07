"""Ranking metrics for the offline evaluation, checked against hand-computed values."""

from __future__ import annotations

import math

import pytest
from sklearn.metrics import cohen_kappa_score

from evaluation.metrics import (
    bootstrap_mean_ci,
    evaluate_profile,
    label_coverage_at_k,
    ndcg_at_k,
    precision_at_k,
    quadratic_weighted_kappa,
    recall_at_k,
    summarize,
)

LABELS = {"a": 0, "b": 2, "c": 1, "d": 2, "e": 0}


def test_precision_counts_unlabelled_as_not_relevant_and_divides_by_k() -> None:
    ranked = ["b", "x", "c", "a"]  # x is unlabelled
    assert precision_at_k(ranked, LABELS, 2) == 0.5
    assert precision_at_k(ranked, LABELS, 4) == 0.5
    # Fewer ranked jobs than k: still divided by k.
    assert precision_at_k(["b"], LABELS, 5) == pytest.approx(0.2)


def test_strict_precision_counts_only_label_two() -> None:
    assert precision_at_k(["b", "c", "d"], LABELS, 3, threshold=2) == pytest.approx(2 / 3)


def test_recall_is_pooled_over_labelled_relevant_jobs() -> None:
    # Relevant (>= 1): b, c, d.
    assert recall_at_k(["b", "a", "c"], LABELS, 3) == pytest.approx(2 / 3)
    assert recall_at_k(["b", "a", "c"], LABELS, 1) == pytest.approx(1 / 3)
    assert recall_at_k(["a"], {"a": 0}, 10) is None


def test_ndcg_matches_hand_computation() -> None:
    ranked = ["a", "b", "c"]
    dcg = 0 + 3 / math.log2(3) + 1 / math.log2(4)
    ideal = 3 / math.log2(2) + 3 / math.log2(3) + 1 / math.log2(4)  # b, d, c
    assert ndcg_at_k(ranked, LABELS, 3) == pytest.approx(dcg / ideal)
    assert ndcg_at_k(["b", "d", "c"], LABELS, 3) == pytest.approx(1.0)
    assert ndcg_at_k(["a"], {"a": 0}, 10) is None


def test_label_coverage() -> None:
    assert label_coverage_at_k(["a", "x", "b", "y"], LABELS, 4) == 0.5
    assert label_coverage_at_k(["a", "x"], LABELS, 10) == 0.5
    assert label_coverage_at_k([], LABELS, 10) is None


@pytest.mark.parametrize("bad_k", [0, -1])
def test_k_must_be_positive(bad_k: int) -> None:
    with pytest.raises(ValueError):
        precision_at_k(["a"], LABELS, bad_k)


def test_duplicate_jobs_in_a_ranking_are_rejected() -> None:
    with pytest.raises(ValueError):
        ndcg_at_k(["b", "b"], LABELS, 10)


def test_evaluate_profile_collects_all_metrics() -> None:
    m = evaluate_profile("P00", ["b", "d", "c", "a", "e"], LABELS)
    assert m.p_at_5 == pytest.approx(3 / 5)
    assert m.p_at_10 == pytest.approx(3 / 10)
    assert m.p_at_5_strict == pytest.approx(2 / 5)
    assert m.recall_at_10 == 1.0
    assert m.ndcg_at_10 == pytest.approx(1.0)
    assert m.coverage_at_10 == 1.0
    assert (m.n_labelled, m.n_relevant) == (5, 3)


def test_evaluate_profile_rejects_labels_outside_0_to_2() -> None:
    with pytest.raises(ValueError):
        evaluate_profile("P00", ["a"], {"a": 3})


def test_bootstrap_is_deterministic_and_brackets_the_mean() -> None:
    values = [0.2, 0.5, 0.9, 0.4, 0.7]
    first = bootstrap_mean_ci(values, seed=7)
    assert first == bootstrap_mean_ci(values, seed=7)
    assert first.mean == pytest.approx(0.54)
    assert first.ci_low <= first.mean <= first.ci_high
    assert first.n_profiles == 5


def test_bootstrap_edge_cases() -> None:
    empty = bootstrap_mean_ci([])
    assert empty.mean is None and empty.n_profiles == 0
    single = bootstrap_mean_ci([0.6])
    assert single.ci_low == single.ci_high == pytest.approx(0.6)


def test_summarize_skips_undefined_metrics() -> None:
    with_relevant = evaluate_profile("P00", ["b"], {"b": 2})
    without_relevant = evaluate_profile("P01", ["a"], {"a": 0})
    summary = summarize([with_relevant, without_relevant])
    assert summary["ndcg_at_10"].n_profiles == 1
    assert summary["p_at_5"].n_profiles == 2


def test_quadratic_kappa_matches_scikit_learn() -> None:
    first = [0, 1, 2, 2, 1, 0, 2, 1]
    second = [0, 2, 2, 1, 1, 0, 2, 0]
    expected = cohen_kappa_score(first, second, weights="quadratic")
    assert quadratic_weighted_kappa(first, second) == pytest.approx(expected)
    assert quadratic_weighted_kappa([0, 1, 2], [0, 1, 2]) == pytest.approx(1.0)


def test_quadratic_kappa_edge_cases() -> None:
    assert quadratic_weighted_kappa([], []) is None
    assert quadratic_weighted_kappa([1, 1], [1, 1]) is None
    with pytest.raises(ValueError):
        quadratic_weighted_kappa([0], [0, 1])
    with pytest.raises(ValueError):
        quadratic_weighted_kappa([3], [0])
