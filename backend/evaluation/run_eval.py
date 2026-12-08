"""Evaluation command line: build labelling pools, evaluate systems, check label agreement.

Run from the backend/ directory::

    python -m evaluation.run_eval pool --profile P00
    python -m evaluation.run_eval evaluate --split dev
    python -m evaluation.run_eval evaluate --split test --confirm-test-run
    python -m evaluation.run_eval agreement

``pool`` appends unlabelled rows to ``labels.csv``; fill in the ``relevance``
column (0, 1 or 2) by hand, following ``evaluation/LABELLING.md``.

The test split is for one evaluation per release candidate, never for tuning:
it needs ``--confirm-test-run``, and every test run is appended to
``test_runs.log`` in the data directory so repeated use is visible.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evaluation.dataset import (
    DEFAULT_DATA_DIR,
    LABELS_FILE,
    SPLITS,
    DatasetError,
    EvalDataset,
    load_dataset,
)
from evaluation.metrics import (
    METRIC_NAMES,
    ProfileMetrics,
    evaluate_profile,
    quadratic_weighted_kappa,
    summarize,
)
from evaluation.pooling import build_pool, write_labelling_sheet
from evaluation.systems import SYSTEMS, Ranker, get_ranker

TEST_RUN_LOG = "test_runs.log"


def previously_tested_profiles(log_path: Path) -> set[str]:
    """Profile IDs that any earlier test-split run evaluated (4th column of the log)."""
    if not log_path.exists():
        return set()
    tested: set[str] = set()
    for line in log_path.read_text(encoding="utf-8").splitlines():
        columns = line.split("\t")
        if len(columns) >= 4 and columns[3]:
            tested.update(columns[3].split(","))
    return tested


def check_test_profiles_not_moved(dataset: EvalDataset, log_path: Path) -> None:
    """A profile once evaluated as test can never be used for tuning (moved to dev)."""
    moved = sorted(
        p.profile_id
        for p in dataset.profiles_in_split("dev")
        if p.profile_id in previously_tested_profiles(log_path)
    )
    if moved:
        raise DatasetError(
            [
                f"{profile_id} was evaluated in the test split before and cannot be in dev"
                for profile_id in moved
            ]
        )


def evaluate_systems(
    dataset: EvalDataset, rankers: Sequence[Ranker], *, split: str, seed: int = 0
) -> dict[str, Any]:
    """Per-profile metrics and summaries for each system on one split."""
    profiles = dataset.profiles_in_split(split)
    report: dict[str, Any] = {
        "corpus_id": dataset.corpus.corpus_id,
        "corpus_fingerprint": dataset.corpus.fingerprint,
        "split": split,
        "profiles": [p.profile_id for p in profiles],
        "systems": {},
    }
    for ranker in rankers:
        per_profile: list[ProfileMetrics] = []
        for profile in profiles:
            labels = dataset.relevance_by_job(profile.profile_id)
            ranked = ranker.rank(profile, dataset.corpus)
            per_profile.append(evaluate_profile(profile.profile_id, ranked, labels))
        summary = summarize(per_profile, seed=seed)
        config = getattr(ranker, "config", None)
        report["systems"][ranker.name] = {
            "config": config() if callable(config) else None,
            "per_profile": [m.as_dict() for m in per_profile],
            "summary": {
                name: {
                    "mean": s.mean,
                    "ci_low": s.ci_low,
                    "ci_high": s.ci_high,
                    "n_profiles": s.n_profiles,
                }
                for name, s in summary.items()
            },
        }
    return report


def format_summary(report: dict[str, Any]) -> str:
    """Markdown table of the mean of every metric per system."""
    header = "| system | " + " | ".join(METRIC_NAMES) + " |"
    lines = [header, "|" + "---|" * (len(METRIC_NAMES) + 1)]
    for name, result in report["systems"].items():
        cells = []
        for metric in METRIC_NAMES:
            mean = result["summary"][metric]["mean"]
            cells.append("n/a" if mean is None else f"{mean:.3f}")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _parse_systems(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    unknown = sorted(set(names) - set(SYSTEMS))
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown systems {unknown}; known: {sorted(SYSTEMS)}")
    return names


def _cmd_pool(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.data_dir)
    profile = next((p for p in dataset.profiles if p.profile_id == args.profile), None)
    if profile is None:
        print(f"error: no profile {args.profile} in {args.data_dir}", file=sys.stderr)
        return 2
    rankings = {name: get_ranker(name).rank(profile, dataset.corpus) for name in args.systems}
    pool = build_pool(
        rankings,
        dataset.corpus.job_ids,
        depth=args.depth,
        n_random=args.random,
        seed=args.seed + int(profile.profile_id[1:]),
    )
    written = write_labelling_sheet(
        args.data_dir / LABELS_FILE,
        profile_id=profile.profile_id,
        pool=pool,
        corpus=dataset.corpus,
        already_labelled=set(dataset.relevance_by_job(profile.profile_id)),
    )
    print(f"{profile.profile_id}: pool of {len(pool)} jobs, {written} new rows to label")
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    if args.split == "test" and not args.confirm_test_run:
        print(
            "error: the test split is evaluated once per release candidate; "
            "pass --confirm-test-run",
            file=sys.stderr,
        )
        return 2
    dataset = load_dataset(args.data_dir)
    check_test_profiles_not_moved(dataset, args.data_dir / TEST_RUN_LOG)
    rankers = [get_ranker(name) for name in args.systems]
    report = evaluate_systems(dataset, rankers, split=args.split, seed=args.seed)
    report["generated_at"] = datetime.now(UTC).isoformat()
    if args.split == "test":
        with (args.data_dir / TEST_RUN_LOG).open("a", encoding="utf-8") as log:
            log.write(
                "\t".join(
                    (
                        report["generated_at"],
                        dataset.corpus.corpus_id,
                        ",".join(args.systems),
                        ",".join(report["profiles"]),
                    )
                )
                + "\n"
            )
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"split={args.split} profiles={len(report['profiles'])}")
    print(format_summary(report))
    return 0


def _cmd_agreement(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.data_dir)
    first, second = dataset.agreement_pairs()
    kappa = quadratic_weighted_kappa(first, second)
    exact = sum(a == b for a, b in zip(first, second, strict=True))
    print(f"pairs labelled twice: {len(first)}")
    if first:
        print(f"exact agreement: {exact / len(first):.3f}")
    print("quadratic weighted kappa: " + ("n/a" if kappa is None else f"{kappa:.3f}"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evaluation.run_eval")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--seed", type=int, default=0)
    sub = parser.add_subparsers(dest="command", required=True)

    pool = sub.add_parser("pool", help="append a blind labelling pool for one profile")
    pool.add_argument("--profile", required=True)
    pool.add_argument("--systems", type=_parse_systems, default=sorted(SYSTEMS))
    pool.add_argument("--depth", type=int, default=10)
    pool.add_argument("--random", type=int, default=2)
    pool.set_defaults(func=_cmd_pool)

    evaluate = sub.add_parser("evaluate", help="score systems on a split")
    evaluate.add_argument("--split", choices=SPLITS, required=True)
    evaluate.add_argument("--systems", type=_parse_systems, default=sorted(SYSTEMS))
    evaluate.add_argument("--report", type=Path, help="write the full report as JSON")
    evaluate.add_argument("--confirm-test-run", action="store_true")
    evaluate.set_defaults(func=_cmd_evaluate)

    agreement = sub.add_parser("agreement", help="intra-rater agreement on pass-2 labels")
    agreement.set_defaults(func=_cmd_agreement)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
