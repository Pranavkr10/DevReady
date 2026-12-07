"""Choose which (profile, job) pairs to label, without revealing which system found them.

Per profile, the pool is the union of the top ``depth`` jobs of every system,
plus ``n_random`` other corpus jobs as a check on the systems' blind spots.
The labelling sheet lists the pool in a seeded random order and never names a
system, so the labeller cannot favour one.
"""

from __future__ import annotations

import csv
import random
from collections.abc import Mapping, Sequence
from pathlib import Path

from evaluation.dataset import LABEL_COLUMNS, Corpus


def build_pool(
    rankings: Mapping[str, Sequence[str]],
    corpus_job_ids: Sequence[str],
    *,
    depth: int = 10,
    n_random: int = 2,
    seed: int = 0,
) -> list[str]:
    """Job IDs to label for one profile, in a blind (seeded, shuffled) order."""
    if depth < 1:
        raise ValueError("depth must be >= 1.")
    if n_random < 0:
        raise ValueError("n_random must be >= 0.")
    known = set(corpus_job_ids)
    pooled: set[str] = set()
    for system in sorted(rankings):
        for job_id in rankings[system][:depth]:
            if job_id not in known:
                raise ValueError(f"System {system!r} ranked job {job_id!r}, not in the corpus.")
            pooled.add(job_id)
    rng = random.Random(seed)
    remaining = sorted(known - pooled)
    pooled.update(rng.sample(remaining, min(n_random, len(remaining))))
    ordered = sorted(pooled)
    rng.shuffle(ordered)
    return ordered


def listed_job_ids(path: Path, profile_id: str) -> set[str]:
    """Job IDs already in the sheet for a profile, labelled or not (pass 1 rows)."""
    if not path.exists():
        return set()
    with path.open(encoding="utf-8", newline="") as handle:
        return {
            (row.get("job_id") or "").strip()
            for row in csv.DictReader(handle)
            if (row.get("profile_id") or "").strip() == profile_id
            and (row.get("pass") or "1").strip() == "1"
        }


def write_labelling_sheet(
    path: Path,
    *,
    profile_id: str,
    pool: Sequence[str],
    corpus: Corpus,
    already_labelled: set[str] | None = None,
) -> int:
    """Write (or append to) a CSV sheet with an empty relevance column; returns rows written.

    The sheet has the labels.csv columns plus title and company for reading;
    those extra columns are ignored when labels are loaded.
    """
    by_id = {job.job_id: job for job in corpus.jobs}
    skip = set(already_labelled or ()) | listed_job_ids(path, profile_id)
    rows = [job_id for job_id in pool if job_id not in skip]
    new_file = not path.exists()
    if new_file:
        columns: Sequence[str] = (*LABEL_COLUMNS, "title", "company")
    else:
        with path.open(encoding="utf-8", newline="") as handle:
            columns = next(csv.reader(handle), None) or ()
        missing = [name for name in LABEL_COLUMNS if name not in columns]
        if missing:
            raise ValueError(f"{path} lacks the columns {missing}; fix its header first.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        if new_file:
            writer.writeheader()
        for job_id in rows:
            job = by_id[job_id]
            writer.writerow(
                {
                    "profile_id": profile_id,
                    "job_id": job_id,
                    "relevance": "",
                    "pass": 1,
                    "labelled_at": "",
                    "note": "",
                    "title": job.title,
                    "company": job.company,
                }
            )
    return len(rows)
