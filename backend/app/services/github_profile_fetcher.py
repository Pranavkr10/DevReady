"""Fetch everything the GitHub analyzer needs for one profile, and serialize it.

This module is the only place that turns GitHub API calls into analyzer inputs.
It performs HTTP only through ``GitHubClient`` and never touches the database;
``github_analyzer.py`` stays pure.

Request budget per selected repository: languages, README, latest commit, plus
``requirements.txt`` only for Python repos and ``package.json`` only for
JavaScript/TypeScript repos. Open issues are fetched only when ``include_issues``
is set, because they don't affect matching or scoring. ``get_repository_details()``
is deliberately not used: it always fetches open issues.

Failure rules:
- User not found, rate limits (primary and secondary) and authentication errors
  abort the whole fetch and propagate unchanged.
- Any other error on a single repository call is recorded as a ``RepoFetchFailure``;
  whatever else was fetched for that repository is kept.
- If more than half of the attempted repositories have a failure, the profile is
  too degraded to trust and ``GitHubProfileIncompleteError`` is raised.
- The whole fetch is bounded by ``timeout_seconds`` (raises ``APITimeoutError``).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, ParamSpec, TypeVar

from app.clients.github_client import GitHubClient, GitHubIssue, GitHubRepository, GitHubUser
from app.core.config import Settings
from app.core.exceptions import (
    APIAuthenticationError,
    APIRateLimitError,
    APITimeoutError,
    DevReadyError,
    ExternalAPIError,
)
from app.services.github_analyzer import RepoAnalysisInput

logger = logging.getLogger(__name__)

SNAPSHOT_SCHEMA_VERSION = 1

PYTHON_MANIFEST_LANGUAGES = frozenset({"Python", "Jupyter Notebook"})
NODE_MANIFEST_LANGUAGES = frozenset({"JavaScript", "TypeScript", "Vue", "Svelte"})
REQUIREMENTS_TXT_PATH = "requirements.txt"
PACKAGE_JSON_PATH = "package.json"

# Errors that make continuing pointless: every further request would fail too,
# and a half-fetched profile would be misleading.
_FATAL_ERRORS: tuple[type[BaseException], ...] = (APIRateLimitError, APIAuthenticationError)

_P = ParamSpec("_P")
_T = TypeVar("_T")


class SnapshotFormatError(DevReadyError, ValueError):
    """Raised when a stored profile snapshot can't be read back."""


class GitHubProfileIncompleteError(ExternalAPIError):
    """Raised when too many repositories failed to produce a trustworthy profile.

    Has no HTTP status; it counts as temporary upstream trouble, so the stale
    cache fallback may be used.
    """

    def __init__(self, *, attempted: int, failed: int) -> None:
        super().__init__(
            f"GitHub profile fetch incomplete: {failed} of {attempted} repositories failed.",
            provider="GitHub",
            status_code=None,
        )
        self.attempted = attempted
        self.failed = failed


# ---------------------------------------------------------------------------
# Snapshot data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GitHubUserSnapshot:
    """User-level GitHub data kept in the profile snapshot."""

    id: int
    login: str
    name: str | None
    avatar_url: str | None
    html_url: str
    bio: str | None
    company: str | None
    location: str | None
    public_repos: int
    followers: int
    following: int
    created_at: datetime | None
    updated_at: datetime | None

    def __post_init__(self) -> None:
        _require_aware_or_none(self.created_at, "created_at")
        _require_aware_or_none(self.updated_at, "updated_at")

    @classmethod
    def from_github_user(cls, user: GitHubUser) -> GitHubUserSnapshot:
        return cls(
            id=user.id,
            login=user.login,
            name=user.name,
            avatar_url=user.avatar_url,
            html_url=user.html_url,
            bio=user.bio,
            company=user.company,
            location=user.location,
            public_repos=user.public_repos,
            followers=user.followers,
            following=user.following,
            created_at=_parse_github_timestamp(user.created_at),
            updated_at=_parse_github_timestamp(user.updated_at),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "login": self.login,
            "name": self.name,
            "avatar_url": self.avatar_url,
            "html_url": self.html_url,
            "bio": self.bio,
            "company": self.company,
            "location": self.location,
            "public_repos": self.public_repos,
            "followers": self.followers,
            "following": self.following,
            "created_at": _format_timestamp(self.created_at),
            "updated_at": _format_timestamp(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GitHubUserSnapshot:
        return cls(
            id=int(data["id"]),
            login=str(data["login"]),
            name=data.get("name"),
            avatar_url=data.get("avatar_url"),
            html_url=str(data.get("html_url") or ""),
            bio=data.get("bio"),
            company=data.get("company"),
            location=data.get("location"),
            public_repos=int(data.get("public_repos") or 0),
            followers=int(data.get("followers") or 0),
            following=int(data.get("following") or 0),
            created_at=_load_timestamp(data.get("created_at")),
            updated_at=_load_timestamp(data.get("updated_at")),
        )


@dataclass(frozen=True, slots=True)
class RepoFetchFailure:
    """One failed call for one repository.

    Holds no error message, so no URLs, tokens or response bodies leak into
    storage or API responses.
    """

    repo_name: str
    operation: str
    error_type: str
    status_code: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_name": self.repo_name,
            "operation": self.operation,
            "error_type": self.error_type,
            "status_code": self.status_code,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RepoFetchFailure:
        status = data.get("status_code")
        return cls(
            repo_name=str(data["repo_name"]),
            operation=str(data["operation"]),
            error_type=str(data["error_type"]),
            status_code=int(status) if status is not None else None,
        )

    def sort_key(self) -> tuple[str, str, str]:
        return (self.repo_name.lower(), self.operation, self.error_type)


@dataclass(frozen=True, slots=True)
class FetchedRepository:
    """Everything fetched for one repository.

    ``None`` for ``readme``, ``requirements_txt`` or ``package_json`` means "not
    available": the file doesn't exist, wasn't relevant for the repo's languages,
    was over the size cap, or its fetch failed (then a ``RepoFetchFailure`` exists).
    ``open_issues`` is ``None`` when issues were not fetched at all.
    """

    github_repo_id: int
    name: str
    full_name: str
    html_url: str
    description: str | None
    primary_language: str | None
    languages: Mapping[str, int]
    topics: tuple[str, ...]
    stars: int
    forks: int
    default_branch: str
    pushed_at: datetime | None
    latest_commit_at: datetime | None
    readme: str | None
    readme_truncated: bool
    requirements_txt: str | None
    package_json: str | None
    open_issues: tuple[GitHubIssue, ...] | None = None

    def __post_init__(self) -> None:
        _require_aware_or_none(self.pushed_at, "pushed_at")
        _require_aware_or_none(self.latest_commit_at, "latest_commit_at")

    def to_analysis_input(self) -> RepoAnalysisInput:
        return RepoAnalysisInput(
            name=self.name,
            pushed_at=_format_timestamp(self.pushed_at),
            primary_language=self.primary_language,
            languages=dict(self.languages),
            readme=self.readme,
            requirements_txt=self.requirements_txt,
            package_json=self.package_json,
            issues=tuple(self.open_issues or ()),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "github_repo_id": self.github_repo_id,
            "name": self.name,
            "full_name": self.full_name,
            "html_url": self.html_url,
            "description": self.description,
            "primary_language": self.primary_language,
            "languages": dict(sorted(self.languages.items())),
            "topics": list(self.topics),
            "stars": self.stars,
            "forks": self.forks,
            "default_branch": self.default_branch,
            "pushed_at": _format_timestamp(self.pushed_at),
            "latest_commit_at": _format_timestamp(self.latest_commit_at),
            "readme": self.readme,
            "readme_truncated": self.readme_truncated,
            "requirements_txt": self.requirements_txt,
            "package_json": self.package_json,
            "open_issues": (
                None
                if self.open_issues is None
                else [_issue_to_dict(issue) for issue in self.open_issues]
            ),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FetchedRepository:
        raw_issues = data.get("open_issues")
        return cls(
            github_repo_id=int(data["github_repo_id"]),
            name=str(data["name"]),
            full_name=str(data.get("full_name") or ""),
            html_url=str(data.get("html_url") or ""),
            description=data.get("description"),
            primary_language=data.get("primary_language"),
            languages={str(k): int(v) for k, v in (data.get("languages") or {}).items()},
            topics=tuple(str(t) for t in (data.get("topics") or [])),
            stars=int(data.get("stars") or 0),
            forks=int(data.get("forks") or 0),
            default_branch=str(data.get("default_branch") or "main"),
            pushed_at=_load_timestamp(data.get("pushed_at")),
            latest_commit_at=_load_timestamp(data.get("latest_commit_at")),
            readme=data.get("readme"),
            readme_truncated=bool(data.get("readme_truncated", False)),
            requirements_txt=data.get("requirements_txt"),
            package_json=data.get("package_json"),
            open_issues=(
                None if raw_issues is None else tuple(_issue_from_dict(i) for i in raw_issues)
            ),
        )


@dataclass(frozen=True, slots=True)
class FetchedProfile:
    """A complete, versioned snapshot of one GitHub profile at ``fetched_at``."""

    user: GitHubUserSnapshot
    repos: tuple[FetchedRepository, ...]
    fetched_at: datetime
    attempted_repo_count: int
    failures: tuple[RepoFetchFailure, ...] = ()
    include_issues: bool = False
    schema_version: int = SNAPSHOT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_aware_or_none(self.fetched_at, "fetched_at")

    @property
    def username(self) -> str:
        return self.user.login

    @property
    def is_partial(self) -> bool:
        return bool(self.failures)

    @property
    def failed_repo_names(self) -> frozenset[str]:
        return frozenset(f.repo_name for f in self.failures)

    def to_analysis_inputs(self) -> list[RepoAnalysisInput]:
        """Inputs for ``analyze_github_profile()``, in snapshot order."""
        return [repo.to_analysis_input() for repo in self.repos]

    def commit_timestamps(self) -> dict[str, str]:
        """Latest commit time per repo name, for the matcher's recency bonus."""
        return {
            repo.name: repo.latest_commit_at.astimezone(UTC).isoformat()
            for repo in self.repos
            if repo.latest_commit_at is not None
        }

    def to_snapshot_dict(self) -> dict[str, Any]:
        """JSON-safe dict. Timestamps are ISO 8601 in UTC; missing values are null."""
        return {
            "schema_version": self.schema_version,
            "fetched_at": _format_timestamp(self.fetched_at),
            "include_issues": self.include_issues,
            "attempted_repo_count": self.attempted_repo_count,
            "is_partial": self.is_partial,
            "failures": [f.to_dict() for f in self.failures],
            "user": self.user.to_dict(),
            "repos": [repo.to_dict() for repo in self.repos],
        }

    def to_snapshot_json(self) -> str:
        """Deterministic JSON: same snapshot, byte-identical output."""
        return json.dumps(
            self.to_snapshot_dict(),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @classmethod
    def from_snapshot_dict(cls, data: Mapping[str, Any]) -> FetchedProfile:
        """Rebuild a snapshot. ``is_partial`` is derived from ``failures``.

        Raises:
            SnapshotFormatError: unknown schema version, missing keys, wrong types,
                or naive/invalid timestamps.
        """
        if not isinstance(data, Mapping):
            raise SnapshotFormatError("Profile snapshot must be a JSON object.")
        version = data.get("schema_version")
        if version != SNAPSHOT_SCHEMA_VERSION:
            raise SnapshotFormatError(
                f"Unsupported profile snapshot schema_version: {version!r} "
                f"(expected {SNAPSHOT_SCHEMA_VERSION})."
            )
        try:
            fetched_at = _load_timestamp(data["fetched_at"])
            if fetched_at is None:
                raise SnapshotFormatError("Profile snapshot is missing fetched_at.")
            return cls(
                user=GitHubUserSnapshot.from_dict(data["user"]),
                repos=tuple(FetchedRepository.from_dict(r) for r in data["repos"]),
                fetched_at=fetched_at,
                attempted_repo_count=int(data["attempted_repo_count"]),
                failures=tuple(RepoFetchFailure.from_dict(f) for f in data.get("failures") or []),
                include_issues=bool(data.get("include_issues", False)),
                schema_version=SNAPSHOT_SCHEMA_VERSION,
            )
        except SnapshotFormatError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise SnapshotFormatError(f"Invalid profile snapshot: {exc!r}") from exc

    @classmethod
    def from_snapshot_json(cls, raw: str) -> FetchedProfile:
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise SnapshotFormatError("Profile snapshot is not valid JSON.") from exc
        return cls.from_snapshot_dict(data)


# ---------------------------------------------------------------------------
# Fetcher
# ---------------------------------------------------------------------------


class GitHubProfileFetcher:
    """Fetches a GitHub profile into a ``FetchedProfile`` under strict limits."""

    def __init__(
        self,
        client: GitHubClient,
        *,
        max_repos: int = 20,
        concurrency: int = 5,
        repo_list_max_pages: int = 1,
        readme_max_chars: int = 4000,
        manifest_max_bytes: int = 65536,
        timeout_seconds: float = 45.0,
        include_issues: bool = False,
        issues_max_pages: int = 1,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        for name, value in (
            ("max_repos", max_repos),
            ("concurrency", concurrency),
            ("repo_list_max_pages", repo_list_max_pages),
            ("readme_max_chars", readme_max_chars),
            ("manifest_max_bytes", manifest_max_bytes),
            ("issues_max_pages", issues_max_pages),
        ):
            if value < 1:
                raise ValueError(f"{name} must be >= 1.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0.")

        self._client = client
        self._max_repos = max_repos
        self._concurrency = concurrency
        self._repo_list_max_pages = repo_list_max_pages
        self._readme_max_chars = readme_max_chars
        self._manifest_max_bytes = manifest_max_bytes
        self._timeout_seconds = timeout_seconds
        self._include_issues = include_issues
        self._issues_max_pages = issues_max_pages
        self._clock = clock or (lambda: datetime.now(UTC))

    @classmethod
    def from_settings(
        cls,
        client: GitHubClient,
        settings: Settings,
        *,
        include_issues: bool = False,
    ) -> GitHubProfileFetcher:
        return cls(
            client,
            max_repos=settings.GITHUB_MAX_REPOS,
            concurrency=settings.GITHUB_FETCH_CONCURRENCY,
            repo_list_max_pages=settings.GITHUB_REPO_LIST_MAX_PAGES,
            readme_max_chars=settings.GITHUB_README_MAX_CHARS,
            manifest_max_bytes=settings.GITHUB_MANIFEST_MAX_BYTES,
            timeout_seconds=settings.GITHUB_FETCH_TIMEOUT_SECONDS,
            include_issues=include_issues,
        )

    async def fetch(self, username: str) -> FetchedProfile:
        """Fetch a profile.

        Raises:
            APINotFoundError: the GitHub user does not exist.
            APIRateLimitError / APIAuthenticationError: aborts the whole fetch.
            APITimeoutError: a request, or the whole fetch, timed out.
            GitHubProfileIncompleteError: more than half of the repositories failed.
            ExternalAPIError: other failures fetching the user or repository list.
        """
        # One semaphore per fetch caps every outbound request, not just repos.
        semaphore = asyncio.Semaphore(self._concurrency)
        try:
            async with asyncio.timeout(self._timeout_seconds):
                return await self._fetch(username, semaphore)
        except TimeoutError as exc:
            raise APITimeoutError(
                f"GitHub profile fetch exceeded {self._timeout_seconds:g}s.",
                provider="GitHub",
            ) from exc

    async def _fetch(self, username: str, semaphore: asyncio.Semaphore) -> FetchedProfile:
        fetched_at = self._clock()
        user = await self._limited(semaphore, self._client.get_user, username)
        repositories = await self._limited(
            semaphore,
            self._client.get_repositories,
            user.login,
            max_pages=self._repo_list_max_pages,
        )
        selected = select_repositories(repositories, self._max_repos)

        results: list[tuple[FetchedRepository, list[RepoFetchFailure]]] = []
        if selected:
            try:
                async with asyncio.TaskGroup() as group:
                    tasks = [
                        group.create_task(self._fetch_repository(semaphore, repo))
                        for repo in selected
                    ]
            except BaseExceptionGroup as group_error:
                raise _pick_error(group_error) from None
            results = [task.result() for task in tasks]

        repos = tuple(repo for repo, _ in results)
        failures = tuple(
            sorted((f for _, repo_failures in results for f in repo_failures), key=_failure_key)
        )
        attempted = len(selected)
        failed = len({f.repo_name for f in failures})
        if attempted and failed * 2 > attempted:
            raise GitHubProfileIncompleteError(attempted=attempted, failed=failed)
        if failures:
            logger.warning(
                "GitHub profile fetch is partial: %d of %d repositories had failures.",
                failed,
                attempted,
            )

        return FetchedProfile(
            user=GitHubUserSnapshot.from_github_user(user),
            repos=repos,
            fetched_at=fetched_at,
            attempted_repo_count=attempted,
            failures=failures,
            include_issues=self._include_issues,
        )

    async def _fetch_repository(
        self,
        semaphore: asyncio.Semaphore,
        repo: GitHubRepository,
    ) -> tuple[FetchedRepository, list[RepoFetchFailure]]:
        failures: list[RepoFetchFailure] = []
        owner = repo.owner or repo.full_name.split("/", 1)[0]

        async def attempt(
            operation: str,
            func: Callable[_P, Awaitable[_T]],
            *args: _P.args,
            **kwargs: _P.kwargs,
        ) -> _T | None:
            try:
                return await self._limited(semaphore, func, *args, **kwargs)
            except _FATAL_ERRORS:
                raise
            except (ExternalAPIError, ValueError) as exc:
                failures.append(
                    RepoFetchFailure(
                        repo_name=repo.name,
                        operation=operation,
                        error_type=type(exc).__name__,
                        status_code=getattr(exc, "status_code", None),
                    )
                )
                return None

        async with asyncio.TaskGroup() as group:
            languages_task = group.create_task(
                attempt("languages", self._client.get_languages, owner, repo.name)
            )
            readme_task = group.create_task(
                attempt("readme", self._client.get_readme, owner, repo.name)
            )
            commit_task = group.create_task(
                attempt("latest_commit", self._client.get_latest_commit, owner, repo.name)
            )
            issues_task = (
                group.create_task(
                    attempt(
                        "open_issues",
                        self._client.get_open_issues,
                        owner,
                        repo.name,
                        max_pages=self._issues_max_pages,
                    )
                )
                if self._include_issues
                else None
            )

        languages = languages_task.result() or {}
        # If the languages call failed, the primary language still guides manifests.
        manifest_languages = set(languages) | ({repo.language} if repo.language else set())
        wants_requirements = bool(manifest_languages & PYTHON_MANIFEST_LANGUAGES)
        wants_package_json = bool(manifest_languages & NODE_MANIFEST_LANGUAGES)

        async with asyncio.TaskGroup() as group:
            requirements_task = (
                group.create_task(
                    attempt(
                        "requirements_txt",
                        self._client.get_file_text,
                        owner,
                        repo.name,
                        REQUIREMENTS_TXT_PATH,
                        max_bytes=self._manifest_max_bytes,
                    )
                )
                if wants_requirements
                else None
            )
            package_json_task = (
                group.create_task(
                    attempt(
                        "package_json",
                        self._client.get_file_text,
                        owner,
                        repo.name,
                        PACKAGE_JSON_PATH,
                        max_bytes=self._manifest_max_bytes,
                    )
                )
                if wants_package_json
                else None
            )

        readme = readme_task.result()
        readme_truncated = readme is not None and len(readme) > self._readme_max_chars
        if readme_truncated:
            readme = readme[: self._readme_max_chars]

        commit = commit_task.result()
        open_issues: tuple[GitHubIssue, ...] | None = None
        if issues_task is not None:
            open_issues = tuple(_normalize_issue(i) for i in issues_task.result() or ())

        fetched = FetchedRepository(
            github_repo_id=repo.id,
            name=repo.name,
            full_name=repo.full_name,
            html_url=repo.html_url,
            description=repo.description,
            primary_language=repo.language,
            languages=dict(sorted(languages.items())),
            topics=tuple(sorted(set(repo.topics))),
            stars=repo.stargazers_count,
            forks=repo.forks_count,
            default_branch=repo.default_branch,
            pushed_at=_parse_github_timestamp(repo.pushed_at),
            latest_commit_at=_parse_github_timestamp(commit.author_date) if commit else None,
            readme=readme,
            readme_truncated=readme_truncated,
            requirements_txt=requirements_task.result() if requirements_task else None,
            package_json=package_json_task.result() if package_json_task else None,
            open_issues=open_issues,
        )
        return fetched, failures

    @staticmethod
    async def _limited(
        semaphore: asyncio.Semaphore,
        func: Callable[_P, Awaitable[_T]],
        *args: _P.args,
        **kwargs: _P.kwargs,
    ) -> _T:
        async with semaphore:
            return await func(*args, **kwargs)


def select_repositories(
    repositories: Sequence[GitHubRepository],
    max_repos: int,
) -> list[GitHubRepository]:
    """Pick up to ``max_repos`` repos, most recently pushed first.

    Deterministic regardless of API order: ties (and missing ``pushed_at``, which
    sorts last) are broken by lower-cased name, then repository id.
    """

    def key(repo: GitHubRepository) -> tuple[bool, float, str, int]:
        pushed = _parse_github_timestamp(repo.pushed_at)
        return (
            pushed is None,
            -(pushed.timestamp() if pushed else 0.0),
            repo.name.lower(),
            repo.id,
        )

    return sorted(repositories, key=key)[:max_repos]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pick_error(group_error: BaseExceptionGroup) -> BaseException:
    """Choose the single error to raise from a (possibly nested) exception group.

    Rate limits win over authentication errors, which win over anything else.
    """
    leaves = _flatten(group_error)
    for wanted in (APIRateLimitError, APIAuthenticationError):
        for exc in leaves:
            if isinstance(exc, wanted):
                return exc
    return leaves[0]


def _flatten(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        flat: list[BaseException] = []
        for inner in error.exceptions:
            flat.extend(_flatten(inner))
        return flat
    return [error]


def _failure_key(failure: RepoFetchFailure) -> tuple[str, str, str]:
    return failure.sort_key()


def _parse_github_timestamp(value: str | None) -> datetime | None:
    """Parse a GitHub ISO timestamp. Invalid or offset-less values become None."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _format_timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat()


def _load_timestamp(value: Any) -> datetime | None:
    """Strict parse for stored snapshots: naive or malformed values are errors."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise SnapshotFormatError(f"Timestamp must be a string, got {type(value).__name__}.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SnapshotFormatError(f"Invalid timestamp: {value!r}.") from exc
    if parsed.tzinfo is None:
        raise SnapshotFormatError(f"Timestamp must include a timezone: {value!r}.")
    return parsed.astimezone(UTC)


def _require_aware_or_none(value: datetime | None, name: str) -> None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError(f"{name} must be timezone-aware.")


def _issue_to_dict(issue: GitHubIssue) -> dict[str, Any]:
    return {
        "id": issue.id,
        "number": issue.number,
        "title": issue.title,
        "state": issue.state,
        "html_url": issue.html_url,
        "labels": list(issue.labels),
        "created_at": _format_timestamp(_parse_github_timestamp(issue.created_at)),
        "updated_at": _format_timestamp(_parse_github_timestamp(issue.updated_at)),
    }


def _normalize_issue(issue: GitHubIssue) -> GitHubIssue:
    """Store issue timestamps in the same UTC ISO form a snapshot round trip yields."""
    return replace(
        issue,
        labels=list(issue.labels),
        created_at=_format_timestamp(_parse_github_timestamp(issue.created_at)),
        updated_at=_format_timestamp(_parse_github_timestamp(issue.updated_at)),
    )


def _issue_from_dict(data: Mapping[str, Any]) -> GitHubIssue:
    created = _load_timestamp(data.get("created_at"))
    updated = _load_timestamp(data.get("updated_at"))
    return GitHubIssue(
        id=int(data["id"]),
        number=int(data["number"]),
        title=str(data.get("title") or ""),
        state=str(data.get("state") or "open"),
        html_url=str(data.get("html_url") or ""),
        labels=[str(label) for label in (data.get("labels") or [])],
        created_at=_format_timestamp(created),
        updated_at=_format_timestamp(updated),
    )
