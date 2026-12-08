"""Evaluation dataset loading, pooling, the TF-IDF baseline and the evaluation CLI."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.matchers.base import MatchTarget, ScoringWeights
from app.services.matchers.tfidf import TfidfMatcher
from evaluation.baselines.tfidf import (
    TFIDF_VECTORIZER_SETTINGS,
    V1_WEIGHTS,
    TfidfBaselineRanker,
)
from evaluation.dataset import (
    Corpus,
    CorpusJob,
    DatasetError,
    load_corpus,
    load_dataset,
    write_corpus,
)
from evaluation.pooling import build_pool, write_labelling_sheet
from evaluation.run_eval import TEST_RUN_LOG, evaluate_systems, main

EXPORTED_AT = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _job(job_id: str, title: str, skills: tuple[str, ...], description: str) -> CorpusJob:
    return CorpusJob(
        job_id=job_id,
        title=title,
        company="Acme",
        location="Berlin",
        is_remote=False,
        url=f"https://example.test/{job_id}",
        description_clean=description,
        required_skills=skills,
        preferred_skills=(),
        content_hash=job_id * 8,
    )


def _corpus() -> Corpus:
    return Corpus(
        corpus_id="corpus-test",
        exported_at=EXPORTED_AT,
        jobs=(
            _job(
                "j1",
                "Python Backend Engineer",
                ("python", "fastapi"),
                "Build FastAPI services in Python with PostgreSQL.",
            ),
            _job(
                "j2",
                "Frontend Developer",
                ("react", "typescript"),
                "React and TypeScript single page applications.",
            ),
            _job("j3", "Data Engineer", ("python", "sql"), "Python pipelines and SQL warehousing."),
            _job("j4", "Nurse", ("nursing",), "Care for patients on the ward."),
        ),
    )


def _request(username: str = "P00") -> dict:
    return {
        "username": username,
        "repositories": [
            {
                "name": "api",
                "pushed_at": "2026-11-25T10:00:00Z",
                "primary_language": "Python",
                "languages": {"Python": 30000},
                "readme": "Async FastAPI backend with PostgreSQL.",
                "requirements_txt": "fastapi==0.115.0\n",
            }
        ],
    }


def _write_data_dir(
    root: Path, *, profiles: dict[str, str], labels: list[dict] | None = None
) -> Path:
    write_corpus(_corpus(), root / "corpus.json")
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    for profile_id, split in profiles.items():
        (root / "profiles" / f"{profile_id}.json").write_text(
            json.dumps({"profile_id": profile_id, "split": split, "request": _request(profile_id)}),
            encoding="utf-8",
        )
    if labels is not None:
        with (root / "labels.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["profile_id", "job_id", "relevance", "pass", "labelled_at", "note"],
            )
            writer.writeheader()
            for row in labels:
                writer.writerow({"pass": 1, "labelled_at": "", "note": "", **row})
    return root


# --- dataset ---------------------------------------------------------------


def test_corpus_round_trips(tmp_path: Path) -> None:
    data = load_dataset(_write_data_dir(tmp_path, profiles={})).corpus
    assert data == _corpus()


def test_write_corpus_never_overwrites_silently(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    write_corpus(_corpus(), path)
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_corpus(_corpus(), path)
    assert path.read_bytes() == before
    write_corpus(_corpus(), path, overwrite=True)
    assert not (tmp_path / "corpus.json.tmp").exists()


def test_load_dataset_with_labels(tmp_path: Path) -> None:
    root = _write_data_dir(
        tmp_path,
        profiles={"P00": "dev", "P01": "test"},
        labels=[
            {"profile_id": "P00", "job_id": "j1", "relevance": 2},
            {"profile_id": "P00", "job_id": "j4", "relevance": 0},
            {"profile_id": "P00", "job_id": "j2", "relevance": ""},  # not labelled yet
            {"profile_id": "P00", "job_id": "j1", "relevance": 1, "pass": 2},
        ],
    )
    dataset = load_dataset(root)
    assert [p.profile_id for p in dataset.profiles_in_split("dev")] == ["P00"]
    assert dataset.relevance_by_job("P00") == {"j1": 2, "j4": 0}
    assert dataset.agreement_pairs() == ([2], [1])


def test_invalid_dataset_lists_every_problem(tmp_path: Path) -> None:
    root = _write_data_dir(
        tmp_path,
        profiles={"P00": "dev"},
        labels=[
            {"profile_id": "P00", "job_id": "missing", "relevance": 1},
            {"profile_id": "P09", "job_id": "j1", "relevance": 1},
            {"profile_id": "P00", "job_id": "j1", "relevance": 5},
            {"profile_id": "P00", "job_id": "j2", "relevance": 1},
            {"profile_id": "P00", "job_id": "j2", "relevance": 0},
            {"profile_id": "P00", "job_id": "j3", "relevance": 1, "pass": 2},
        ],
    )
    with pytest.raises(DatasetError) as info:
        load_dataset(root)
    text = "\n".join(info.value.problems)
    assert "not in the corpus" in text
    assert "unknown profile 'P09'" in text
    assert "relevance must be one of" in text
    assert "labelled twice in pass 1" in text
    assert "pass 2 label without a pass 1 label" in text


@pytest.mark.parametrize(
    ("profile", "message"),
    [
        ({"profile_id": "alice", "split": "dev", "request": _request()}, "must look like P00"),
        ({"profile_id": "P00", "split": "train", "request": _request()}, "split must be"),
        ({"profile_id": "P00", "split": "dev", "request": {"username": ""}}, "valid /match"),
        (
            {"profile_id": "P00", "split": "dev", "request": _request("octocat")},
            "must be the pseudonym 'P00'",
        ),
        (
            {"profile_id": "P00", "split": "dev", "request": {**_request(), "keyword": "python"}},
            r"must not set \['keyword'\]",
        ),
        (
            {
                "profile_id": "P00",
                "split": "dev",
                "request": {**_request(), "remote": True, "weights": {"overlap": 1.0}},
            },
            r"must not set \['remote', 'weights'\]",
        ),
    ],
)
def test_invalid_profile_files(tmp_path: Path, profile: dict, message: str) -> None:
    root = _write_data_dir(tmp_path, profiles={})
    (root / "profiles" / "P00.json").write_text(json.dumps(profile), encoding="utf-8")
    with pytest.raises(DatasetError, match=message):
        load_dataset(root)


def test_missing_corpus_is_a_dataset_error(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="missing corpus"):
        load_dataset(tmp_path)


def test_naive_exported_at_is_rejected(tmp_path: Path) -> None:
    data = _corpus().to_dict()
    data["exported_at"] = "2026-12-01T12:00:00"
    (tmp_path / "corpus.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DatasetError, match="timezone"):
        load_dataset(tmp_path)


# --- pooling ---------------------------------------------------------------


def test_pool_is_union_of_top_k_plus_random_and_deterministic() -> None:
    ids = [f"j{i}" for i in range(20)]
    rankings = {"a": ids[:12], "b": list(reversed(ids))}
    pool = build_pool(rankings, ids, depth=3, n_random=2, seed=1)
    assert {"j0", "j1", "j2", "j19", "j18", "j17"} <= set(pool)
    assert len(pool) == 8
    assert pool == build_pool(rankings, ids, depth=3, n_random=2, seed=1)
    assert len(set(pool)) == len(pool)


def test_pool_rejects_jobs_outside_the_corpus() -> None:
    with pytest.raises(ValueError, match="not in the corpus"):
        build_pool({"a": ["zz"]}, ["j1"])


def test_labelling_sheet_does_not_repeat_listed_jobs(tmp_path: Path) -> None:
    sheet = tmp_path / "labels.csv"
    corpus = _corpus()
    assert write_labelling_sheet(sheet, profile_id="P00", pool=["j1", "j2"], corpus=corpus) == 2
    assert write_labelling_sheet(sheet, profile_id="P00", pool=["j2", "j3"], corpus=corpus) == 1
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert [r["job_id"] for r in rows] == ["j1", "j2", "j3"]
    assert all(r["relevance"] == "" for r in rows)
    assert "system" not in rows[0]


# --- baseline --------------------------------------------------------------


def test_tfidf_baseline_ranks_whole_corpus_deterministically(tmp_path: Path) -> None:
    root = _write_data_dir(tmp_path, profiles={"P00": "dev"})
    dataset = load_dataset(root)
    ranker = TfidfBaselineRanker()
    ranked = ranker.rank(dataset.profiles[0], dataset.corpus)
    assert sorted(ranked) == ["j1", "j2", "j3", "j4"]
    assert ranked[0] == "j1"  # Python + FastAPI profile
    assert ranked[-1] == "j4"
    assert ranked == ranker.rank(dataset.profiles[0], dataset.corpus)


# --- command line ------------------------------------------------------------


def test_cli_pool_then_evaluate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _write_data_dir(tmp_path, profiles={"P00": "dev", "P01": "test"})
    assert (
        main(["--data-dir", str(root), "pool", "--profile", "P00", "--depth", "2", "--random", "1"])
        == 0
    )
    sheet = root / "labels.csv"
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    assert len(rows) == 3
    relevance = {"j1": "2", "j2": "0", "j3": "1", "j4": "0"}
    for row in rows:
        row["relevance"] = relevance[row["job_id"]]
    with sheet.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    report_path = tmp_path / "report.json"
    assert (
        main(["--data-dir", str(root), "evaluate", "--split", "dev", "--report", str(report_path)])
        == 0
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["profiles"] == ["P00"]
    summary = report["systems"]["tfidf_v1"]["summary"]
    assert summary["ndcg_at_10"]["n_profiles"] == 1
    assert "| tfidf_v1 |" in capsys.readouterr().out


def test_cli_test_split_needs_confirmation_and_is_logged(tmp_path: Path) -> None:
    root = _write_data_dir(tmp_path, profiles={"P01": "test"}, labels=[])
    assert main(["--data-dir", str(root), "evaluate", "--split", "test"]) == 2
    assert not (root / TEST_RUN_LOG).exists()
    assert main(["--data-dir", str(root), "evaluate", "--split", "test", "--confirm-test-run"]) == 0
    assert "corpus-test" in (root / TEST_RUN_LOG).read_text(encoding="utf-8")


def test_cli_reports_dataset_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--data-dir", str(tmp_path), "agreement"]) == 2
    assert "missing corpus" in capsys.readouterr().err


def test_a_profile_evaluated_as_test_cannot_move_to_dev(tmp_path: Path) -> None:
    root = _write_data_dir(tmp_path, profiles={"P00": "dev", "P01": "test"}, labels=[])
    assert main(["--data-dir", str(root), "evaluate", "--split", "test", "--confirm-test-run"]) == 0
    last_line = (root / TEST_RUN_LOG).read_text(encoding="utf-8").splitlines()[-1]
    assert last_line.split("\t")[3] == "P01"

    (root / "profiles" / "P01.json").write_text(
        json.dumps({"profile_id": "P01", "split": "dev", "request": _request("P01")}),
        encoding="utf-8",
    )
    assert main(["--data-dir", str(root), "evaluate", "--split", "dev"]) == 2


def test_dev_evaluation_never_ranks_test_profiles(tmp_path: Path) -> None:
    root = _write_data_dir(tmp_path, profiles={"P00": "dev", "P01": "test"}, labels=[])
    dataset = load_dataset(root)
    seen: list[str] = []

    class SpyRanker:
        name = "spy"

        def rank(self, profile, corpus):
            seen.append(profile.profile_id)
            return list(corpus.job_ids)

    report = evaluate_systems(dataset, [SpyRanker()], split="dev")
    assert seen == ["P00"]
    assert report["profiles"] == ["P00"]


def test_tfidf_baseline_ignores_runtime_weight_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    root = _write_data_dir(tmp_path, profiles={"P00": "dev"})
    dataset = load_dataset(root)
    before = TfidfBaselineRanker().rank(dataset.profiles[0], dataset.corpus)
    monkeypatch.setattr(settings, "MATCH_WEIGHT_OVERLAP", 0.0)
    monkeypatch.setattr(settings, "MATCH_WEIGHT_RECENCY", 0.0)
    monkeypatch.setattr(settings, "MATCH_WEIGHT_TFIDF", 1.0)
    assert TfidfBaselineRanker().rank(dataset.profiles[0], dataset.corpus) == before
    assert V1_WEIGHTS == ScoringWeights(overlap=0.65, recency=0.20, tfidf=0.15)


def test_tfidf_baseline_scores_against_the_whole_corpus(tmp_path: Path) -> None:
    """The TF-IDF vocabulary is fitted on every corpus job, never on a filtered subset."""
    root = _write_data_dir(tmp_path, profiles={"P00": "dev"})
    dataset = load_dataset(root)
    fitted: list[int] = []
    original = TfidfMatcher.score_batch

    def spy(self, profile_text, jobs):
        fitted.append(len(jobs))
        return original(self, profile_text, jobs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(TfidfMatcher, "score_batch", spy)
        TfidfBaselineRanker().rank(dataset.profiles[0], dataset.corpus)
    assert fitted == [len(dataset.corpus.jobs)]


# --- corpus format and fingerprint -------------------------------------------


def test_fingerprint_ignores_job_order_and_export_time() -> None:
    corpus = _corpus()
    reordered = Corpus(
        corpus_id="other-id",
        exported_at=EXPORTED_AT.replace(year=2027),
        jobs=tuple(reversed(corpus.jobs)),
    )
    assert reordered.fingerprint == corpus.fingerprint


def test_loading_rejects_a_corpus_edited_after_export(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    write_corpus(_corpus(), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["jobs"][0]["required_skills"].append("go")
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DatasetError, match="fingerprint does not match"):
        load_corpus(path)


def test_loading_rejects_format_version_1(tmp_path: Path) -> None:
    path = tmp_path / "corpus.json"
    write_corpus(_corpus(), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 1
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DatasetError, match="format_version must be 2"):
        load_corpus(path)


# --- TF-IDF settings ------------------------------------------------------------


def test_runtime_vectorizer_matches_the_documented_baseline_settings() -> None:
    """A change to the matcher, or to a scikit-learn default it relies on, fails here."""
    corpus = _corpus()
    matcher = TfidfMatcher()
    targets = [
        MatchTarget(
            job_id=job.job_id,
            title=job.title,
            company=job.company,
            url=job.url,
            description_clean=job.description_clean,
        )
        for job in corpus.jobs
    ]
    matcher.score_batch("python fastapi", targets)
    params = matcher._cached_corpus.vectorizer.get_params()
    for key, expected in TFIDF_VECTORIZER_SETTINGS.items():
        assert params[key] == expected, key


def test_report_records_the_corpus_fingerprint_and_baseline_config(tmp_path: Path) -> None:
    dataset = load_dataset(_write_data_dir(tmp_path, profiles={"P00": "dev"}))
    report = evaluate_systems(dataset, [TfidfBaselineRanker()], split="dev")

    assert report["corpus_fingerprint"] == dataset.corpus.fingerprint
    config = report["systems"]["tfidf_v1"]["config"]
    assert config["weights"] == {"overlap": 0.65, "recency": 0.20, "tfidf": 0.15}
    assert config["vectorizer"]["ngram_range"] == [1, 1]
    assert config["scikit_learn_version"]
    json.dumps(report)  # JSON-ready


# --- offline boundary -------------------------------------------------------------


def test_the_application_never_imports_the_evaluation_package() -> None:
    import ast

    app_dir = Path(__file__).resolve().parents[2] / "app"
    offenders = []
    for path in app_dir.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [
                f"{path.name}: {n}"
                for n in names
                if n == "evaluation" or n.startswith("evaluation.")
            ]
    assert offenders == []


def test_importing_the_app_loads_no_evaluation_module() -> None:
    import subprocess
    import sys

    code = (
        "import sys, app.main; "
        "print(sorted(m for m in sys.modules if m == 'evaluation' or m.startswith('evaluation.')))"
    )
    backend = Path(__file__).resolve().parents[2]
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=backend, capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"
