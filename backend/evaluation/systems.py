"""Ranking systems compared by the evaluation, behind one small interface.

Each system ranks the whole frozen corpus for one profile. Systems registered
here: ``tfidf_v1`` (the current production engine). The MiniLM hybrid is added
when it exists (steps 5.4.3b and 5.4.5).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from evaluation.dataset import Corpus, EvalProfile


class Ranker(Protocol):
    """Ranks every corpus job for a profile, best first."""

    name: str

    def rank(self, profile: EvalProfile, corpus: Corpus) -> list[str]: ...


# A ranker may also offer ``config() -> dict``: its fixed settings, which the
# evaluation report records next to its metrics.


def _tfidf_v1() -> Ranker:
    from evaluation.baselines.tfidf import TfidfBaselineRanker

    return TfidfBaselineRanker()


SYSTEMS: dict[str, Callable[[], Ranker]] = {
    "tfidf_v1": _tfidf_v1,
}


def get_ranker(name: str) -> Ranker:
    try:
        factory = SYSTEMS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown system {name!r}; known: {sorted(SYSTEMS)}.") from exc
    return factory()
