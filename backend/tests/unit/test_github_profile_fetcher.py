"""Unit tests for GitHubProfileFetcher and the versioned profile snapshot."""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from app.clients.github_client import GitHubCommit, GitHubIssue, GitHubRepository, GitHubUser
from app.core.config import Settings
from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    APITimeoutError,
    ExternalAPIError,
)
from app.services.github_analyzer import analyze_github_profile
from app.services.github_profile_fetcher import (
    SNAPSHOT_SCHEMA_VERSION,
    FetchedProfile,
    FetchedRepository,
    GitHubProfileFetcher,
    GitHubProfileIncompleteError,
    GitHubUserSnapshot,
    SnapshotFormatError,
    select_repositories,
)
from app.services.taxonomy import DEFAULT_TAXONOMY_PATH, SkillTaxonomy

FIXED_NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


# --- fakes and builders ------------------------------------------------------


def make_user(login: str = "octo") -> GitHubUser:
    return GitHubUser(
        id=42,
        login=login,
        name="Octo Cat",
        avatar_url="https://avatars.example/42",
        html_url=f"https://github.com/{login}",
        bio="Builds things",
        company=None,
        location="Pune",
        public_repos=3,
        followers=10,
        following=2,
        created_at="2015-01-01T00:00:00Z",
        updated_at="2026-11-30T08:00:00Z",
    )


def make_repo(
    repo_id: int,
    name: str,
    *,
    language: str | None = "Python",
    pushed_at: str | None = "2026-11-20T10:00:00Z",
    topics: list[str] | None = None,
) -> GitHubRepository:
    return GitHubRepository(
        id=repo_id,
        name=name,
        full_name=f"octo/{name}",
        owner="octo",
        description=f"{name} repo",
        html_url=f"https://github.com/octo/{name}",
        language=language,
        topics=topics or [],
        stargazers_count=repo_id,
        forks_count=0,
        open_issues_count=0,
        size=100,
        is_fork=False,
        is_archived=False,
        is_disabled=False,
        default_branch="main",
        pushed_at=pushed_at,
        updated_at=pushed_at,
    )


class FakeGitHubClient:
    """Records every call and the peak number of concurrent requests.

    Per-repo responses are looked up by repo name; a value that is an exception
    instance is raised instead of returned.
    """

    def __init__(
        self,
        *,
        user: GitHubUser | Exception | None = None,
        repos: list[GitHubRepository] | Exception | None = None,
        languages: dict[str, Any] | None = None,
        readmes: dict[str, Any] | None = None,
        commits: dict[str, Any] | None = None,
        files: dict[tuple[str, str], Any] | None = None,
        issues: dict[str, Any] | None = None,
        delay: float = 0.0,
    ) -> None:
        self.user = make_user() if user is None else user
        self.repos = [] if repos is None else repos
        self.languages = languages or {}
        self.readmes = readmes or {}
        self.commits = commits or {}
        self.files = files or {}
        self.issues = issues or {}
        self.delay = delay
        self.calls: list[tuple[Any, ...]] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def _respond(self, call: tuple[Any, ...], value: Any) -> Any:
        self.calls.append(call)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay)
            if isinstance(value, Exception):
                raise value
            return value
        finally:
            self.in_flight -= 1

    async def get_user(self, username: str) -> GitHubUser:
        return await self._respond(("user", username), self.user)

    async def get_repositories(self, username: str, *, max_pages: int | None = None):
        return await self._respond(("repos", username, max_pages), self.repos)

    async def get_languages(self, owner: str, repo: str) -> dict[str, int]:
        return await self._respond(("languages", repo), self.languages.get(repo, {}))

    async def get_readme(self, owner: str, repo: str) -> str | None:
        return await self._respond(("readme", repo), self.readmes.get(repo))

    async def get_latest_commit(self, owner: str, repo: str) -> GitHubCommit | None:
        return await self._respond(("latest_commit", repo), self.commits.get(repo))

    async def get_file_text(self, owner: str, repo: str, path: str, *, max_bytes: int):
        return await self._respond(("file", repo, path, max_bytes), self.files.get((repo, path)))

    async def get_open_issues(self, owner: str, repo: str, *, max_pages: int | None = None):
        return await self._respond(("issues", repo, max_pages), self.issues.get(repo, []))

    async def get_repository_details(self, owner: str, repo: str):  # pragma: no cover
        raise AssertionError("fetcher must not call get_repository_details (fetches issues)")

    def ops(self, op: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == op]


def commit(date: str = "2026-11-25T09:30:00Z") -> GitHubCommit:
    return GitHubCommit(
        sha="abc", message="msg", author_name="Octo", author_date=date, html_url=None
    )


def fetcher(client: FakeGitHubClient, **kwargs: Any) -> GitHubProfileFetcher:
    kwargs.setdefault("clock", lambda: FIXED_NOW)
    return GitHubProfileFetcher(client, **kwargs)  # type: ignore[arg-type]


def server_error(status: int = 500) -> ExternalAPIError:
    return ExternalAPIError(f"HTTP {status}", provider="GitHub", status_code=status)


@pytest.fixture(scope="module")
def taxonomy() -> SkillTaxonomy:
    return SkillTaxonomy.from_json_file(DEFAULT_TAXONOMY_PATH)


def standard_client(**overrides: Any) -> FakeGitHubClient:
    params: dict[str, Any] = {
        "repos": [
            make_repo(1, "api", language="Python", topics=["web", "api", "web"]),
            make_repo(2, "web", language="TypeScript", pushed_at="2026-11-22T10:00:00Z"),
            make_repo(3, "tool", language="Go", pushed_at="2026-10-01T10:00:00Z"),
        ],
        "languages": {
            "api": {"Python": 9000, "Dockerfile": 100},
            "web": {"TypeScript": 7000, "CSS": 500},
            "tool": {"Go": 4000},
        },
        "readmes": {"api": "# API\nBuilt with FastAPI.", "web": "# Web", "tool": None},
        "commits": {"api": commit(), "web": commit("2026-11-22T10:00:00+05:30"), "tool": None},
        "files": {
            ("api", "requirements.txt"): "fastapi==0.110\nsqlalchemy>=2\n",
            ("web", "package.json"): json.dumps({"dependencies": {"react": "^18"}}),
        },
    }
    params.update(overrides)
    return FakeGitHubClient(**params)


# --- successful fetch --------------------------------------------------------


@pytest.mark.asyncio
async def test_successful_fetch_builds_complete_snapshot() -> None:
    client = standard_client()
    profile = await fetcher(client).fetch("octo")

    assert profile.username == "octo"
    assert profile.fetched_at == FIXED_NOW
    assert profile.attempted_repo_count == 3
    assert profile.is_partial is False
    assert profile.failures == ()
    assert profile.schema_version == SNAPSHOT_SCHEMA_VERSION
    # Most recently pushed first.
    assert [r.name for r in profile.repos] == ["web", "api", "tool"]

    api = next(r for r in profile.repos if r.name == "api")
    assert api.github_repo_id == 1
    assert api.languages == {"Dockerfile": 100, "Python": 9000}
    assert api.topics == ("api", "web")  # sorted, de-duplicated
    assert api.stars == 1
    assert api.requirements_txt == "fastapi==0.110\nsqlalchemy>=2\n"
    assert api.package_json is None
    assert api.readme == "# API\nBuilt with FastAPI."
    assert api.readme_truncated is False
    assert api.pushed_at == datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
    assert api.latest_commit_at == datetime(2026, 11, 25, 9, 30, tzinfo=UTC)
    assert api.open_issues is None  # not fetched

    web = next(r for r in profile.repos if r.name == "web")
    assert web.package_json is not None and web.requirements_txt is None
    # +05:30 offset normalized to UTC.
    assert web.latest_commit_at == datetime(2026, 11, 22, 4, 30, tzinfo=UTC)

    tool = next(r for r in profile.repos if r.name == "tool")
    assert tool.readme is None and tool.latest_commit_at is None

    assert profile.user.login == "octo"
    assert profile.user.created_at == datetime(2015, 1, 1, tzinfo=UTC)


@pytest.mark.asyncio
async def test_only_relevant_manifests_are_requested_and_issues_skipped_by_default() -> None:
    client = standard_client()
    await fetcher(client, manifest_max_bytes=1234).fetch("octo")

    assert sorted(c[1:3] for c in client.ops("file")) == [
        ("api", "requirements.txt"),
        ("web", "package.json"),
    ]
    assert all(c[3] == 1234 for c in client.ops("file"))
    assert client.ops("issues") == []
    # Exactly: user + repo list + 3 calls per repo + 2 manifests.
    assert len(client.calls) == 2 + 3 * 3 + 2
    assert client.ops("repos") == [("repos", "octo", 1)]


@pytest.mark.asyncio
async def test_manifest_gating_falls_back_to_primary_language_when_languages_fail() -> None:
    client = standard_client(
        repos=[make_repo(1, "api", language="Python"), make_repo(2, "a2"), make_repo(3, "a3")],
        languages={"api": server_error(502)},
    )
    profile = await fetcher(client).fetch("octo")

    assert ("file", "api", "requirements.txt", 65536) in client.calls
    api = next(r for r in profile.repos if r.name == "api")
    assert api.languages == {}
    assert profile.failures[0].operation == "languages"


@pytest.mark.asyncio
async def test_jupyter_and_vue_repos_get_manifests() -> None:
    client = FakeGitHubClient(
        repos=[make_repo(1, "nb", language=None), make_repo(2, "ui", language=None)],
        languages={"nb": {"Jupyter Notebook": 10}, "ui": {"Vue": 10}},
    )
    await fetcher(client).fetch("octo")
    assert sorted(c[1:3] for c in client.ops("file")) == [
        ("nb", "requirements.txt"),
        ("ui", "package.json"),
    ]


@pytest.mark.asyncio
async def test_empty_repository_list() -> None:
    client = FakeGitHubClient(repos=[])
    profile = await fetcher(client).fetch("octo")

    assert profile.repos == ()
    assert profile.attempted_repo_count == 0
    assert profile.is_partial is False
    assert [c[0] for c in client.calls] == ["user", "repos"]


@pytest.mark.asyncio
async def test_readme_truncation() -> None:
    client = standard_client(readmes={"api": "x" * 5000, "web": "short", "tool": None})
    profile = await fetcher(client, readme_max_chars=4000).fetch("octo")

    api = next(r for r in profile.repos if r.name == "api")
    web = next(r for r in profile.repos if r.name == "web")
    assert len(api.readme or "") == 4000 and api.readme_truncated is True
    assert web.readme == "short" and web.readme_truncated is False


@pytest.mark.asyncio
async def test_include_issues_uses_issue_endpoint_with_page_cap() -> None:
    issue = GitHubIssue(
        id=7,
        number=3,
        title="Bug",
        state="open",
        html_url="https://github.com/octo/api/issues/3",
        labels=["bug"],
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-02T00:00:00Z",
    )
    client = standard_client(issues={"api": [issue]})
    profile = await fetcher(client, include_issues=True).fetch("octo")

    assert sorted(c[1] for c in client.ops("issues")) == ["api", "tool", "web"]
    assert all(c[2] == 1 for c in client.ops("issues"))
    api = next(r for r in profile.repos if r.name == "api")
    assert api.open_issues is not None and api.open_issues[0].number == 3
    assert next(r for r in profile.repos if r.name == "web").open_issues == ()
    assert profile.include_issues is True


# --- repository selection ----------------------------------------------------


@pytest.mark.asyncio
async def test_repo_cap_selects_most_recently_pushed() -> None:
    repos = [
        make_repo(i, f"r{i:02d}", pushed_at=f"2026-11-{i:02d}T00:00:00Z", language="Go")
        for i in range(1, 26)
    ]
    client = FakeGitHubClient(repos=repos)
    profile = await fetcher(client, max_repos=20).fetch("octo")

    assert profile.attempted_repo_count == 20
    assert [r.name for r in profile.repos] == [f"r{i:02d}" for i in range(25, 5, -1)]
    assert len(client.ops("languages")) == 20


def test_select_repositories_is_deterministic_regardless_of_input_order() -> None:
    repos = [
        make_repo(1, "Beta", pushed_at="2026-11-01T00:00:00Z"),
        make_repo(2, "alpha", pushed_at="2026-11-01T00:00:00Z"),  # tie -> by name
        make_repo(3, "newest", pushed_at="2026-11-30T00:00:00+05:30"),
        make_repo(4, "never-pushed", pushed_at=None),  # last
        make_repo(5, "bad-date", pushed_at="not-a-date"),  # treated as missing
    ]
    expected = ["newest", "alpha", "Beta", "bad-date", "never-pushed"]
    for seed in range(5):
        shuffled = repos[:]
        random.Random(seed).shuffle(shuffled)
        assert [r.name for r in select_repositories(shuffled, 10)] == expected
    assert [r.name for r in select_repositories(repos, 2)] == ["newest", "alpha"]


# --- concurrency -------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 2, 5])
async def test_outbound_requests_never_exceed_concurrency_limit(limit: int) -> None:
    repos = [make_repo(i, f"r{i}", language="Python") for i in range(1, 13)]
    client = FakeGitHubClient(repos=repos, delay=0.005)
    await fetcher(client, concurrency=limit).fetch("octo")

    assert client.max_in_flight == limit  # reached, and never exceeded
    assert client.in_flight == 0


# --- partial and failed fetches ----------------------------------------------


@pytest.mark.asyncio
async def test_single_repository_failure_yields_partial_profile() -> None:
    client = standard_client(
        readmes={"api": APITimeoutError("slow", provider="GitHub"), "web": "# Web", "tool": None},
    )
    profile = await fetcher(client).fetch("octo")

    assert profile.is_partial is True
    assert len(profile.repos) == 3
    [failure] = profile.failures
    assert (failure.repo_name, failure.operation, failure.error_type, failure.status_code) == (
        "api",
        "readme",
        "APITimeoutError",
        None,
    )
    api = next(r for r in profile.repos if r.name == "api")
    assert api.readme is None
    assert api.requirements_txt is not None  # rest of the repo was still fetched


@pytest.mark.asyncio
async def test_failure_records_status_code_and_no_message() -> None:
    client = standard_client(commits={"api": server_error(503), "web": None, "tool": None})
    profile = await fetcher(client).fetch("octo")

    [failure] = profile.failures
    assert failure.status_code == 503 and failure.error_type == "ExternalAPIError"
    assert set(failure.to_dict()) == {"repo_name", "operation", "error_type", "status_code"}


@pytest.mark.asyncio
async def test_repo_not_found_between_list_and_detail_is_a_repo_failure() -> None:
    gone = APINotFoundError("gone", provider="GitHub", status_code=404)
    client = standard_client(languages={"api": gone, "web": {"TypeScript": 1}, "tool": {}})
    profile = await fetcher(client).fetch("octo")
    assert profile.failures[0].error_type == "APINotFoundError"


@pytest.mark.asyncio
async def test_more_than_half_failing_raises_incomplete_error() -> None:
    client = standard_client(
        readmes={"api": server_error(), "web": server_error(), "tool": None},
    )
    with pytest.raises(GitHubProfileIncompleteError) as info:
        await fetcher(client).fetch("octo")
    assert (info.value.attempted, info.value.failed) == (3, 2)
    assert info.value.status_code is None


@pytest.mark.asyncio
async def test_exactly_half_failing_is_still_partial() -> None:
    repos = [make_repo(i, f"r{i}", language="Go") for i in range(1, 5)]
    client = FakeGitHubClient(
        repos=repos,
        # Two failures in the same repo count once.
        readmes={"r1": server_error(), "r2": server_error()},
        commits={"r1": server_error()},
    )
    profile = await fetcher(client).fetch("octo")
    assert profile.is_partial and profile.failed_repo_names == {"r1", "r2"}
    assert len(profile.failures) == 3


@pytest.mark.asyncio
async def test_user_not_found_propagates_without_repo_calls() -> None:
    client = FakeGitHubClient(user=APINotFoundError("nope", provider="GitHub", status_code=404))
    with pytest.raises(APINotFoundError):
        await fetcher(client).fetch("ghost")
    assert [c[0] for c in client.calls] == ["user"]


@pytest.mark.asyncio
async def test_repo_list_server_error_propagates() -> None:
    client = FakeGitHubClient(repos=server_error(502))
    with pytest.raises(ExternalAPIError) as info:
        await fetcher(client).fetch("octo")
    assert info.value.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fatal",
    [
        APIRateLimitError("limit", provider="GitHub", status_code=403, reset_at=1),
        APIRateLimitError("secondary", provider="GitHub", status_code=403, retry_after=60),
        APIAuthenticationError("bad token", provider="GitHub", status_code=401),
    ],
    ids=["primary-rate-limit", "secondary-rate-limit", "auth"],
)
async def test_rate_limit_and_auth_errors_abort_whole_fetch(fatal: Exception) -> None:
    repos = [make_repo(i, f"r{i}", language="Python") for i in range(1, 11)]
    client = FakeGitHubClient(repos=repos, languages={"r10": fatal}, delay=0.01)

    with pytest.raises(type(fatal)) as info:
        await fetcher(client, concurrency=3).fetch("octo")

    assert info.value is fatal
    assert client.in_flight == 0  # remaining work was cancelled, nothing left running
    # Aborted early: far fewer than the 2 + 10 * 4 calls a full fetch would make.
    assert len(client.calls) < 2 + 10 * 4


@pytest.mark.asyncio
async def test_rate_limit_preferred_when_several_fatal_errors_occur() -> None:
    repos = [make_repo(1, "a", language="Go"), make_repo(2, "b", language="Go")]
    client = FakeGitHubClient(
        repos=repos,
        languages={
            "a": APIAuthenticationError("auth", provider="GitHub", status_code=401),
            "b": APIRateLimitError("limit", provider="GitHub"),
        },
    )
    with pytest.raises(APIRateLimitError):
        await fetcher(client, concurrency=5).fetch("octo")


@pytest.mark.asyncio
async def test_overall_timeout_raises_api_timeout_and_cancels_requests() -> None:
    repos = [make_repo(i, f"r{i}") for i in range(1, 6)]
    client = FakeGitHubClient(repos=repos, delay=0.05)

    with pytest.raises(APITimeoutError) as info:
        await fetcher(client, timeout_seconds=0.12).fetch("octo")

    assert "0.12s" in str(info.value)
    assert info.value.provider == "GitHub"
    assert client.in_flight == 0


# --- analyzer integration ----------------------------------------------------


@pytest.mark.asyncio
async def test_snapshot_feeds_the_real_analyzer(taxonomy: SkillTaxonomy) -> None:
    profile = await fetcher(standard_client()).fetch("octo")

    analysis = analyze_github_profile(
        profile.username,
        profile.to_analysis_inputs(),
        taxonomy,
        reference_time=FIXED_NOW,
    )
    skills = set(analysis.demonstrated_skills)
    assert {"Python", "FastAPI", "SQLAlchemy", "TypeScript", "React", "Go"} <= skills
    assert profile.commit_timestamps() == {
        "api": "2026-11-25T09:30:00+00:00",
        "web": "2026-11-22T04:30:00+00:00",
    }


# --- snapshot serialization --------------------------------------------------


@pytest.mark.asyncio
async def test_snapshot_json_round_trip_is_lossless_and_deterministic() -> None:
    issue = GitHubIssue(
        id=1,
        number=1,
        title="t",
        state="open",
        html_url="u",
        labels=["a"],
        created_at="2026-11-01T00:00:00Z",
        updated_at=None,
    )
    client = standard_client(
        issues={"api": [issue]},
        readmes={"api": server_error(), "web": "é ünïcode ✓", "tool": None},
    )
    profile = await fetcher(client, include_issues=True).fetch("octo")

    raw = profile.to_snapshot_json()
    restored = FetchedProfile.from_snapshot_json(raw)

    assert restored == profile
    assert restored.to_snapshot_json() == raw  # byte-identical
    assert restored.is_partial is True
    assert "é ünïcode ✓" in raw  # stored as UTF-8, not \\u escapes

    data = json.loads(raw)
    assert data["schema_version"] == 1
    assert data["fetched_at"] == "2026-12-04T12:00:00+00:00"
    tool = next(r for r in data["repos"] if r["name"] == "tool")
    # Missing README, manifests and commit are explicit nulls, not absent keys.
    for key in ("readme", "requirements_txt", "package_json", "latest_commit_at"):
        assert key in tool and tool[key] is None
    assert list(tool["languages"]) == sorted(tool["languages"])


@pytest.mark.asyncio
async def test_snapshot_without_issues_round_trips_none() -> None:
    profile = await fetcher(standard_client()).fetch("octo")
    data = profile.to_snapshot_dict()
    assert all(r["open_issues"] is None for r in data["repos"])
    assert FetchedProfile.from_snapshot_dict(data) == profile


def test_snapshot_json_is_independent_of_input_dict_order() -> None:
    repo = FetchedRepository(
        github_repo_id=1,
        name="r",
        full_name="o/r",
        html_url="",
        description=None,
        primary_language=None,
        languages={"Zig": 1, "Ada": 2},
        topics=(),
        stars=0,
        forks=0,
        default_branch="main",
        pushed_at=None,
        latest_commit_at=None,
        readme=None,
        readme_truncated=False,
        requirements_txt=None,
        package_json=None,
    )
    reordered = replace(repo, languages={"Ada": 2, "Zig": 1})
    user = GitHubUserSnapshot.from_github_user(make_user())
    a = FetchedProfile(user=user, repos=(repo,), fetched_at=FIXED_NOW, attempted_repo_count=1)
    b = FetchedProfile(user=user, repos=(reordered,), fetched_at=FIXED_NOW, attempted_repo_count=1)
    assert a.to_snapshot_json() == b.to_snapshot_json()


@pytest.mark.asyncio
async def test_snapshot_rejects_unknown_version_missing_keys_and_bad_timestamps() -> None:
    good = (await fetcher(standard_client()).fetch("octo")).to_snapshot_dict()

    for bad_version in (None, 0, 2, "1"):
        with pytest.raises(SnapshotFormatError):
            FetchedProfile.from_snapshot_dict({**good, "schema_version": bad_version})

    for key in ("user", "repos", "fetched_at", "attempted_repo_count"):
        broken = {k: v for k, v in good.items() if k != key}
        with pytest.raises(SnapshotFormatError):
            FetchedProfile.from_snapshot_dict(broken)

    with pytest.raises(SnapshotFormatError):
        FetchedProfile.from_snapshot_dict({**good, "fetched_at": "2026-12-04T12:00:00"})  # naive
    with pytest.raises(SnapshotFormatError):
        FetchedProfile.from_snapshot_dict({**good, "fetched_at": "yesterday"})

    bad_repo = {**good["repos"][0], "pushed_at": "2026-11-20T10:00:00"}
    with pytest.raises(SnapshotFormatError):
        FetchedProfile.from_snapshot_dict({**good, "repos": [bad_repo]})

    with pytest.raises(SnapshotFormatError):
        FetchedProfile.from_snapshot_json("{not json")
    with pytest.raises(SnapshotFormatError):
        FetchedProfile.from_snapshot_dict(["not", "a", "dict"])  # type: ignore[arg-type]


def test_naive_datetimes_are_rejected_at_construction() -> None:
    user = GitHubUserSnapshot.from_github_user(make_user())
    with pytest.raises(ValueError):
        FetchedProfile(
            user=user, repos=(), fetched_at=datetime(2026, 12, 4), attempted_repo_count=0
        )
    with pytest.raises(ValueError):
        replace(user, created_at=datetime(2020, 1, 1))


# --- configuration -----------------------------------------------------------


def test_from_settings_uses_configured_limits() -> None:
    settings = Settings(
        _env_file=None,
        GITHUB_MAX_REPOS=7,
        GITHUB_FETCH_CONCURRENCY=3,
        GITHUB_REPO_LIST_MAX_PAGES=2,
        GITHUB_README_MAX_CHARS=100,
        GITHUB_MANIFEST_MAX_BYTES=2048,
        GITHUB_FETCH_TIMEOUT_SECONDS=9.5,
    )
    built = GitHubProfileFetcher.from_settings(FakeGitHubClient(), settings)  # type: ignore[arg-type]
    assert (
        built._max_repos,
        built._concurrency,
        built._repo_list_max_pages,
        built._readme_max_chars,
        built._manifest_max_bytes,
        built._timeout_seconds,
        built._include_issues,
    ) == (7, 3, 2, 100, 2048, 9.5, False)


def test_default_settings_match_approved_limits() -> None:
    s = Settings(_env_file=None)
    assert (
        s.PROFILE_CACHE_TTL_MINUTES,
        s.GITHUB_MAX_REPOS,
        s.GITHUB_FETCH_CONCURRENCY,
        s.GITHUB_FETCH_TIMEOUT_SECONDS,
        s.GITHUB_README_MAX_CHARS,
        s.GITHUB_MANIFEST_MAX_BYTES,
    ) == (15, 20, 5, 45.0, 4000, 65536)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_repos": 0},
        {"concurrency": 0},
        {"readme_max_chars": 0},
        {"manifest_max_bytes": 0},
        {"timeout_seconds": 0},
    ],
)
def test_invalid_fetcher_limits_raise(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        GitHubProfileFetcher(FakeGitHubClient(), **kwargs)  # type: ignore[arg-type]
