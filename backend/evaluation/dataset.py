"""Frozen evaluation dataset: one job corpus, pseudonymous profiles and graded labels.

Layout of a data directory (default ``evaluation/data/``, gitignored)::

    corpus.json           frozen eligible jobs (written by evaluation.export_corpus)
    profiles/P00.json     one frozen /match request per profile, plus its split
    labels.csv            profile_id,job_id,relevance,pass,labelled_at,note

Profile IDs are pseudonyms (``P00`` = the project owner, ``P01``... = volunteers),
and each frozen request uses its profile ID as ``username``: no real GitHub
username is stored. Repository names and README text are kept because ranking
needs them; they stay in this gitignored directory.
Consent records are kept outside this directory and outside the repository.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.schemas.jobs import MatchRequest
from evaluation.metrics import LABEL_VALUES

DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"
CORPUS_FILE = "corpus.json"
PROFILES_DIR = "profiles"
LABELS_FILE = "labels.csv"
CORPUS_FORMAT_VERSION = 2
"""2: adds ``source``, ``external_id`` and ``fingerprint``. Version 1 was never
exported, so it is not read."""

PROFILE_ID_PATTERN = re.compile(r"^P\d{2}$")
SPLITS: tuple[str, ...] = ("dev", "test")
LABEL_PASSES: tuple[int, ...] = (1, 2)
LABEL_COLUMNS: tuple[str, ...] = (
    "profile_id",
    "job_id",
    "relevance",
    "pass",
    "labelled_at",
    "note",
)


class DatasetError(ValueError):
    """The evaluation data is missing or inconsistent; ``problems`` lists every issue."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("Invalid evaluation dataset:\n- " + "\n- ".join(self.problems))


@dataclass(frozen=True, slots=True)
class CorpusJob:
    """One job as it was when the corpus was frozen."""

    job_id: str
    title: str
    company: str
    location: str | None
    is_remote: bool
    url: str
    description_clean: str
    required_skills: tuple[str, ...]
    preferred_skills: tuple[str, ...]
    content_hash: str
    published_at: str | None = None
    source: str = ""
    """Provider name, e.g. ``arbeitnow``. With ``external_id`` it identifies the
    job even if the database is rebuilt and row UUIDs (``job_id``) change."""
    external_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "source": self.source,
            "external_id": self.external_id,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "is_remote": self.is_remote,
            "url": self.url,
            "description_clean": self.description_clean,
            "required_skills": list(self.required_skills),
            "preferred_skills": list(self.preferred_skills),
            "content_hash": self.content_hash,
            "published_at": self.published_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CorpusJob:
        return cls(
            job_id=str(data["job_id"]),
            title=str(data["title"]),
            company=str(data["company"]),
            location=data.get("location"),
            is_remote=bool(data.get("is_remote", False)),
            url=str(data.get("url", "")),
            description_clean=str(data.get("description_clean", "")),
            required_skills=tuple(data.get("required_skills") or ()),
            preferred_skills=tuple(data.get("preferred_skills") or ()),
            content_hash=str(data["content_hash"]),
            published_at=data.get("published_at"),
            source=str(data.get("source") or ""),
            external_id=str(data.get("external_id") or ""),
        )


def corpus_fingerprint(jobs: Iterable[CorpusJob]) -> str:
    """``sha256:<hex>`` of the jobs' content, independent of export time and order.

    Canonical form: every job's ``to_dict()``, sorted by ``job_id``, as compact
    JSON with sorted keys and UTF-8 text. Two exports of the same database state
    have the same fingerprint; any change to a job's fields changes it.
    """
    canonical = json.dumps(
        [job.to_dict() for job in sorted(jobs, key=lambda job: job.job_id)],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Corpus:
    """The frozen set of eligible jobs every system ranks."""

    corpus_id: str
    exported_at: datetime
    jobs: tuple[CorpusJob, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def job_ids(self) -> tuple[str, ...]:
        return tuple(job.job_id for job in self.jobs)

    @property
    def fingerprint(self) -> str:
        return corpus_fingerprint(self.jobs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_version": CORPUS_FORMAT_VERSION,
            "corpus_id": self.corpus_id,
            "fingerprint": self.fingerprint,
            "exported_at": self.exported_at.isoformat(),
            "metadata": dict(self.metadata),
            "jobs": [job.to_dict() for job in self.jobs],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Corpus:
        if data.get("format_version") != CORPUS_FORMAT_VERSION:
            raise DatasetError(
                [
                    f"corpus format_version must be {CORPUS_FORMAT_VERSION}, "
                    f"got {data.get('format_version')!r}"
                ]
            )
        exported_at = datetime.fromisoformat(str(data["exported_at"]))
        if exported_at.tzinfo is None:
            raise DatasetError(["corpus exported_at must include a timezone"])
        jobs = tuple(CorpusJob.from_dict(item) for item in data["jobs"])
        ids = [job.job_id for job in jobs]
        if len(set(ids)) != len(ids):
            raise DatasetError(["corpus contains the same job_id twice"])
        expected = corpus_fingerprint(jobs)
        if data.get("fingerprint") != expected:
            raise DatasetError(
                [
                    "corpus fingerprint does not match its jobs (was the file edited after "
                    f"export?): stored {data.get('fingerprint')!r}, computed {expected!r}"
                ]
            )
        return cls(
            corpus_id=str(data["corpus_id"]),
            exported_at=exported_at.astimezone(UTC),
            jobs=jobs,
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True, slots=True)
class EvalProfile:
    """A pseudonymous candidate: the frozen /match request and its split."""

    profile_id: str
    split: str
    request: MatchRequest


@dataclass(frozen=True, slots=True)
class Label:
    """One graded judgement of one job for one profile."""

    profile_id: str
    job_id: str
    relevance: int
    pass_no: int
    labelled_at: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class EvalDataset:
    """Corpus, profiles and labels, already cross-checked."""

    corpus: Corpus
    profiles: tuple[EvalProfile, ...]
    labels: tuple[Label, ...]

    def profiles_in_split(self, split: str) -> tuple[EvalProfile, ...]:
        if split not in SPLITS:
            raise ValueError(f"split must be one of {SPLITS}.")
        return tuple(p for p in self.profiles if p.split == split)

    def relevance_by_job(self, profile_id: str) -> dict[str, int]:
        """First-pass labels of one profile; these are the labels metrics use."""
        return {
            label.job_id: label.relevance
            for label in self.labels
            if label.profile_id == profile_id and label.pass_no == 1
        }

    def agreement_pairs(self) -> tuple[list[int], list[int]]:
        """First- and second-pass relevance for every pair labelled twice."""
        first = {(lb.profile_id, lb.job_id): lb.relevance for lb in self.labels if lb.pass_no == 1}
        firsts: list[int] = []
        seconds: list[int] = []
        for lb in sorted(
            (lb for lb in self.labels if lb.pass_no == 2),
            key=lambda lb: (lb.profile_id, lb.job_id),
        ):
            firsts.append(first[(lb.profile_id, lb.job_id)])
            seconds.append(lb.relevance)
        return firsts, seconds


def load_corpus(path: Path) -> Corpus:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DatasetError([f"missing corpus file: {path}"]) from exc
    return Corpus.from_dict(data)


def write_corpus(corpus: Corpus, path: Path, *, overwrite: bool = False) -> None:
    """Write a corpus file atomically; an existing file is kept unless ``overwrite``.

    The JSON goes to a temporary file in the same directory first and then
    replaces the target in one step, so a crash never leaves a half-written corpus.
    """
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists; refusing to overwrite it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps(corpus.to_dict(), ensure_ascii=False, indent=1, sort_keys=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# /match request fields that would narrow or re-weight a ranking. Every system
# ranks the whole frozen corpus with its own fixed configuration, so a frozen
# profile must leave these unset; otherwise they would be silently ignored.
FORBIDDEN_REQUEST_FIELDS: tuple[str, ...] = ("keyword", "location", "remote", "weights")


def _load_profile(path: Path, problems: list[str]) -> EvalProfile | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        problems.append(f"{path.name}: not valid JSON ({exc.msg})")
        return None
    profile_id = str(data.get("profile_id", ""))
    if not PROFILE_ID_PATTERN.match(profile_id):
        problems.append(f"{path.name}: profile_id {profile_id!r} must look like P00")
        return None
    if path.stem != profile_id:
        problems.append(f"{path.name}: file name must be {profile_id}.json")
    split = data.get("split")
    if split not in SPLITS:
        problems.append(f"{profile_id}: split must be one of {SPLITS}, got {split!r}")
        return None
    try:
        request = MatchRequest.model_validate(data.get("request"))
    except ValidationError as exc:
        problems.append(f"{profile_id}: request is not a valid /match payload ({exc})")
        return None
    if request.username != profile_id:
        problems.append(
            f"{profile_id}: request.username must be the pseudonym {profile_id!r}, "
            "not a real GitHub username"
        )
    set_fields = [name for name in FORBIDDEN_REQUEST_FIELDS if getattr(request, name) is not None]
    if set_fields:
        problems.append(
            f"{profile_id}: request must not set {set_fields}; evaluation ranks the whole "
            "frozen corpus with each system's fixed configuration"
        )
    return EvalProfile(profile_id=profile_id, split=split, request=request)


def _parse_label_row(row: Mapping[str, str], line: int, problems: list[str]) -> Label | None:
    try:
        relevance = int(row["relevance"])
        pass_no = int(row.get("pass") or 1)
    except (TypeError, ValueError):
        problems.append(f"labels.csv line {line}: relevance and pass must be integers")
        return None
    if relevance not in LABEL_VALUES:
        problems.append(f"labels.csv line {line}: relevance must be one of {LABEL_VALUES}")
        return None
    if pass_no not in LABEL_PASSES:
        problems.append(f"labels.csv line {line}: pass must be one of {LABEL_PASSES}")
        return None
    return Label(
        profile_id=(row.get("profile_id") or "").strip(),
        job_id=(row.get("job_id") or "").strip(),
        relevance=relevance,
        pass_no=pass_no,
        labelled_at=(row.get("labelled_at") or "").strip(),
        note=(row.get("note") or "").strip(),
    )


def load_labels(path: Path, problems: list[str]) -> list[Label]:
    if not path.exists():
        return []
    labels: list[Label] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = set(LABEL_COLUMNS[:3]) - set(reader.fieldnames or ())
        if missing:
            problems.append(f"labels.csv: missing columns {sorted(missing)}")
            return []
        for line, row in enumerate(reader, start=2):
            if not any((value or "").strip() for value in row.values()):
                continue
            if not (row.get("relevance") or "").strip():
                continue  # an unlabelled row of a labelling sheet
            label = _parse_label_row(row, line, problems)
            if label is not None:
                labels.append(label)
    return labels


def validate(corpus: Corpus, profiles: list[EvalProfile], labels: list[Label]) -> list[str]:
    """Cross-checks between files; returns problems instead of raising."""
    problems: list[str] = []
    profile_ids = [p.profile_id for p in profiles]
    if len(set(profile_ids)) != len(profile_ids):
        problems.append("the same profile_id appears in more than one profile file")
    known_profiles = set(profile_ids)
    known_jobs = set(corpus.job_ids)
    seen: set[tuple[str, str, int]] = set()
    first_pass: set[tuple[str, str]] = set()
    for lb in labels:
        if lb.profile_id not in known_profiles:
            problems.append(f"label for unknown profile {lb.profile_id!r}")
        if lb.job_id not in known_jobs:
            problems.append(f"label for job {lb.job_id!r}, which is not in the corpus")
        key = (lb.profile_id, lb.job_id, lb.pass_no)
        if key in seen:
            problems.append(f"{lb.profile_id}/{lb.job_id}: labelled twice in pass {lb.pass_no}")
        seen.add(key)
        if lb.pass_no == 1:
            first_pass.add((lb.profile_id, lb.job_id))
    for lb in labels:
        if lb.pass_no == 2 and (lb.profile_id, lb.job_id) not in first_pass:
            problems.append(f"{lb.profile_id}/{lb.job_id}: pass 2 label without a pass 1 label")
    return problems


def load_dataset(data_dir: Path = DEFAULT_DATA_DIR) -> EvalDataset:
    """Load and cross-check a data directory; raises DatasetError listing every problem."""
    corpus = load_corpus(data_dir / CORPUS_FILE)
    problems: list[str] = []
    profiles: list[EvalProfile] = []
    profile_dir = data_dir / PROFILES_DIR
    for path in sorted(profile_dir.glob("*.json")) if profile_dir.exists() else []:
        profile = _load_profile(path, problems)
        if profile is not None:
            profiles.append(profile)
    labels = load_labels(data_dir / LABELS_FILE, problems)
    problems.extend(validate(corpus, profiles, labels))
    if problems:
        raise DatasetError(problems)
    return EvalDataset(corpus=corpus, profiles=tuple(profiles), labels=tuple(labels))
