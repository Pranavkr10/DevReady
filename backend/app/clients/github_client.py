"""Async GitHub REST API v3 client."""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from app.clients.base import BaseAsyncAPIClient
from app.core.exceptions import (
    APIAuthenticationError,
    APINotFoundError,
    APIRateLimitError,
    ConfigurationError,
    ExternalAPIError,
    InvalidResponseError,
)

GITHUB_API_BASE_URL = "https://api.github.com"
_LINK_NEXT_PATTERN = re.compile(r'<([^>]+)>;\s*rel="next"')


@dataclass(frozen=True, slots=True)
class GitHubUser:
    """Normalized GitHub user profile payload."""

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
    created_at: str | None
    updated_at: str | None


@dataclass(frozen=True, slots=True)
class GitHubRepository:
    """Normalized GitHub repository metadata."""

    id: int
    name: str
    full_name: str
    owner: str
    description: str | None
    html_url: str
    language: str | None
    topics: list[str]
    stargazers_count: int
    forks_count: int
    open_issues_count: int
    size: int
    is_fork: bool
    is_archived: bool
    is_disabled: bool
    default_branch: str
    pushed_at: str | None
    updated_at: str | None

    @property
    def is_eligible(self) -> bool:
        """Whether the repository contains meaningful non-forked source code."""
        return not self.is_fork and not self.is_archived and not self.is_disabled and self.size > 0


@dataclass(frozen=True, slots=True)
class GitHubCommit:
    """Normalized latest commit summary for a repository."""

    sha: str
    message: str
    author_name: str | None
    author_date: str | None
    html_url: str | None


@dataclass(frozen=True, slots=True)
class GitHubIssue:
    """Normalized open issue (excluding pull requests)."""

    id: int
    number: int
    title: str
    state: str
    html_url: str
    labels: list[str]
    created_at: str | None
    updated_at: str | None


@dataclass(frozen=True, slots=True)
class GitHubRepositoryDetails:
    """Aggregated detail payload for a single eligible GitHub repository."""

    owner: str
    repo: str
    readme: str | None
    latest_commit: GitHubCommit | None
    open_issues: list[GitHubIssue] = field(default_factory=list)


class GitHubClient(BaseAsyncAPIClient):
    """Reusable async client for GitHub's REST API."""

    provider_name = "GitHub"

    def __init__(
        self,
        token: str,
        *,
        base_url: str = GITHUB_API_BASE_URL,
        timeout: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        cleaned_token = token.strip() if token else ""
        if not cleaned_token:
            raise ConfigurationError(
                "GITHUB_TOKEN is missing or empty. Configure a valid GitHub Personal Access Token."
            )

        headers = {
            "Authorization": f"Bearer {cleaned_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DevReady-Backend/1.0",
        }
        super().__init__(
            base_url=base_url,
            timeout=timeout,
            default_headers=headers,
            http_client=http_client,
        )

    async def get_user(self, username: str) -> GitHubUser:
        """Fetch a GitHub user's public profile (`GET /users/{username}`)."""
        clean_username = self._validate_segment(username, "username")
        data = await self._get_json(f"/users/{quote(clean_username, safe='')}")
        if not isinstance(data, dict):
            raise InvalidResponseError(
                "Expected a JSON object for GitHub user profile.",
                provider=self.provider_name,
            )

        return GitHubUser(
            id=int(data["id"]),
            login=str(data["login"]),
            name=data.get("name"),
            avatar_url=data.get("avatar_url"),
            html_url=str(data.get("html_url", "")),
            bio=data.get("bio"),
            company=data.get("company"),
            location=data.get("location"),
            public_repos=int(data.get("public_repos", 0)),
            followers=int(data.get("followers", 0)),
            following=int(data.get("following", 0)),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
        )

    async def get_repositories(
        self,
        username: str,
        *,
        include_forks: bool = False,
        include_archived: bool = False,
        include_empty: bool = False,
        max_pages: int | None = None,
    ) -> list[GitHubRepository]:
        """Fetch paginated repositories for a user (`GET /users/{username}/repos`).

        By default, forks, archived/disabled repos, and empty repos (`size == 0`)
        are filtered out to prevent unnecessary downstream detail requests.
        """
        clean_username = self._validate_segment(username, "username")
        initial_path = f"/users/{quote(clean_username, safe='')}/repos"
        raw_items = await self._get_paginated(
            initial_path,
            params={"sort": "pushed", "per_page": 100},
            max_pages=max_pages,
        )

        repositories = [self._parse_repository(item) for item in raw_items]
        return self.filter_eligible_repositories(
            repositories,
            include_forks=include_forks,
            include_archived=include_archived,
            include_empty=include_empty,
        )

    @staticmethod
    def filter_eligible_repositories(
        repositories: list[GitHubRepository],
        *,
        include_forks: bool = False,
        include_archived: bool = False,
        include_empty: bool = False,
    ) -> list[GitHubRepository]:
        """Filter repositories before making expensive per-repo detail calls."""
        eligible: list[GitHubRepository] = []
        for repo in repositories:
            if not include_forks and repo.is_fork:
                continue
            if not include_archived and (repo.is_archived or repo.is_disabled):
                continue
            if not include_empty and repo.size <= 0:
                continue
            eligible.append(repo)
        return eligible

    async def get_readme(self, owner: str, repo: str) -> str | None:
        """Fetch and decode a repository README (`GET /repos/{owner}/{repo}/readme`).

        Returns `None` when the repository has no README (`404`).
        """
        clean_owner = self._validate_segment(owner, "owner")
        clean_repo = self._validate_segment(repo, "repo")
        path = f"/repos/{quote(clean_owner, safe='')}/{quote(clean_repo, safe='')}/readme"

        response = await self._request("GET", path)
        if response.status_code == 404:
            return None
        self._raise_for_status(response)

        data = self._decode_json(response)
        if not isinstance(data, dict):
            raise InvalidResponseError(
                "Expected a JSON object for GitHub README response.",
                provider=self.provider_name,
                status_code=response.status_code,
            )

        content = data.get("content")
        if content is None:
            return None

        encoding = (data.get("encoding") or "").lower()
        if encoding == "base64":
            return self._decode_base64_text(str(content), response.status_code)
        if isinstance(content, str):
            return content
        raise InvalidResponseError(
            f"Unsupported README content type or encoding: {encoding!r}.",
            provider=self.provider_name,
            status_code=response.status_code,
        )

    async def get_latest_commit(self, owner: str, repo: str) -> GitHubCommit | None:
        """Fetch the most recent commit (`GET /repos/{owner}/{repo}/commits?per_page=1`).

        Returns `None` when the repository is empty (`409` or empty commit list).
        """
        clean_owner = self._validate_segment(owner, "owner")
        clean_repo = self._validate_segment(repo, "repo")
        path = f"/repos/{quote(clean_owner, safe='')}/{quote(clean_repo, safe='')}/commits"

        response = await self._request("GET", path, params={"per_page": 1})
        # GitHub returns 409 Conflict ("Git Repository is empty.") when a repo has no commits.
        if response.status_code == 409:
            return None
        self._raise_for_status(response)

        data = self._decode_json(response)
        if not isinstance(data, list):
            raise InvalidResponseError(
                "Expected a JSON list for GitHub commits response.",
                provider=self.provider_name,
                status_code=response.status_code,
            )
        if not data:
            return None

        commit_item = data[0]
        commit_meta = commit_item.get("commit") or {}
        author_meta = commit_meta.get("author") or {}
        return GitHubCommit(
            sha=str(commit_item.get("sha", "")),
            message=str(commit_meta.get("message", "")),
            author_name=author_meta.get("name"),
            author_date=author_meta.get("date"),
            html_url=commit_item.get("html_url"),
        )

    async def get_open_issues(
        self,
        owner: str,
        repo: str,
        *,
        max_pages: int | None = None,
    ) -> list[GitHubIssue]:
        """Fetch open issues (`GET /repos/{owner}/{repo}/issues?state=open`), excluding PRs."""
        clean_owner = self._validate_segment(owner, "owner")
        clean_repo = self._validate_segment(repo, "repo")
        path = f"/repos/{quote(clean_owner, safe='')}/{quote(clean_repo, safe='')}/issues"

        raw_items = await self._get_paginated(
            path,
            params={"state": "open", "per_page": 100},
            max_pages=max_pages,
            allow_gone=True,
        )

        issues: list[GitHubIssue] = []
        for item in raw_items:
            # GitHub's /issues endpoint returns both issues and pull requests;
            # pull requests always contain a "pull_request" object.
            if "pull_request" in item:
                continue
            labels = [
                str(label["name"])
                for label in (item.get("labels") or [])
                if isinstance(label, dict) and "name" in label
            ]
            issues.append(
                GitHubIssue(
                    id=int(item["id"]),
                    number=int(item["number"]),
                    title=str(item.get("title", "")),
                    state=str(item.get("state", "open")),
                    html_url=str(item.get("html_url", "")),
                    labels=labels,
                    created_at=item.get("created_at"),
                    updated_at=item.get("updated_at"),
                )
            )
        return issues

    async def get_repository_details(
        self,
        owner: str,
        repo: str,
    ) -> GitHubRepositoryDetails:
        """Concurrently fetch README, latest commit, and open issues for a repository."""
        readme, latest_commit, open_issues = await asyncio.gather(
            self.get_readme(owner, repo),
            self.get_latest_commit(owner, repo),
            self.get_open_issues(owner, repo),
        )
        return GitHubRepositoryDetails(
            owner=owner,
            repo=repo,
            readme=readme,
            latest_commit=latest_commit,
            open_issues=open_issues,
        )

    async def get_languages(self, owner: str, repo: str) -> dict[str, int]:
        """Fetch Linguist language byte counts (`GET /repos/{owner}/{repo}/languages`).

        Returns `{}` for repositories without detectable code. A missing repository
        raises `APINotFoundError`.
        """
        clean_owner = self._validate_segment(owner, "owner")
        clean_repo = self._validate_segment(repo, "repo")
        path = f"/repos/{quote(clean_owner, safe='')}/{quote(clean_repo, safe='')}/languages"

        data = await self._get_json(path)
        if not isinstance(data, dict):
            raise InvalidResponseError(
                "Expected a JSON object for GitHub languages response.",
                provider=self.provider_name,
            )

        languages: dict[str, int] = {}
        for name, byte_count in data.items():
            if isinstance(name, str) and isinstance(byte_count, int) and byte_count >= 0:
                languages[name] = byte_count
        return languages

    async def get_file_text(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        max_bytes: int,
    ) -> str | None:
        """Fetch a text file from the default branch (`GET /repos/{owner}/{repo}/contents/{path}`).

        Returns `None` when the file does not exist (`404`), the path is a directory,
        symlink or submodule, the file is larger than `max_bytes`, or GitHub omits the
        content (files over 1 MB).
        """
        if max_bytes <= 0:
            raise ValueError("max_bytes must be > 0.")
        clean_owner = self._validate_segment(owner, "owner")
        clean_repo = self._validate_segment(repo, "repo")
        clean_path = self._validate_file_path(path)
        api_path = (
            f"/repos/{quote(clean_owner, safe='')}/{quote(clean_repo, safe='')}"
            f"/contents/{quote(clean_path, safe='/')}"
        )

        response = await self._request("GET", api_path)
        if response.status_code == 404:
            return None
        self._raise_for_status(response)

        data = self._decode_json(response)
        if isinstance(data, list):
            # The path is a directory.
            return None
        if not isinstance(data, dict):
            raise InvalidResponseError(
                "Expected a JSON object for GitHub file contents response.",
                provider=self.provider_name,
                status_code=response.status_code,
            )
        if data.get("type") != "file":
            return None

        size = data.get("size")
        if isinstance(size, int) and size > max_bytes:
            return None

        content = data.get("content")
        encoding = (data.get("encoding") or "").lower()
        if not isinstance(content, str) or encoding != "base64" or not content:
            # GitHub returns encoding "none" and empty content for files over 1 MB.
            return None

        text = self._decode_base64_text(content, response.status_code)
        if len(text.encode("utf-8")) > max_bytes:
            return None
        return text

    async def _get_json(
        self,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self._request("GET", path_or_url, params=params)
        self._raise_for_status(response)
        return self._decode_json(response)

    async def _get_paginated(
        self,
        initial_path: str,
        *,
        params: dict[str, Any] | None = None,
        max_pages: int | None = None,
        allow_gone: bool = False,
    ) -> list[dict[str, Any]]:
        """Follow GitHub `Link` header `rel="next"` URLs across pages."""
        results: list[dict[str, Any]] = []
        next_target: str | None = initial_path
        next_params: dict[str, Any] | None = params
        pages_fetched = 0

        while next_target is not None:
            if max_pages is not None and pages_fetched >= max_pages:
                break

            response = await self._request("GET", next_target, params=next_params)
            if allow_gone and response.status_code == 410:
                return []
            self._raise_for_status(response)

            payload = self._decode_json(response)
            if not isinstance(payload, list):
                raise InvalidResponseError(
                    "Expected a JSON array for paginated GitHub response.",
                    provider=self.provider_name,
                    status_code=response.status_code,
                )

            results.extend(item for item in payload if isinstance(item, dict))
            pages_fetched += 1
            next_target = self._extract_next_link(response.headers.get("Link"))
            # Query parameters are already encoded in GitHub's Link next URL.
            next_params = None

        return results

    @staticmethod
    def _extract_next_link(link_header: str | None) -> str | None:
        if not link_header:
            return None
        match = _LINK_NEXT_PATTERN.search(link_header)
        return match.group(1) if match else None

    def _raise_for_status(self, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return

        message = self._extract_error_message(response)
        status = response.status_code

        if status == 401:
            raise APIAuthenticationError(
                f"GitHub authentication failed: {message}",
                provider=self.provider_name,
                status_code=status,
            )

        if self._is_rate_limit_response(response, message):
            reset_at = self._parse_int_header(response.headers.get("X-RateLimit-Reset"))
            retry_after = self._parse_int_header(response.headers.get("Retry-After"))
            raise APIRateLimitError(
                f"GitHub API rate limit exceeded: {message}",
                provider=self.provider_name,
                status_code=status,
                reset_at=reset_at,
                retry_after=retry_after,
            )

        if status == 404:
            raise APINotFoundError(
                f"GitHub resource not found: {message}",
                provider=self.provider_name,
                status_code=status,
            )

        raise ExternalAPIError(
            f"GitHub API error (HTTP {status}): {message}",
            provider=self.provider_name,
            status_code=status,
        )

    @staticmethod
    def _is_rate_limit_response(response: httpx.Response, message: str) -> bool:
        if response.status_code == 429:
            return True
        if response.status_code == 403:
            remaining = response.headers.get("X-RateLimit-Remaining")
            if remaining == "0" or "Retry-After" in response.headers:
                return True
            lowered = message.lower()
            # Covers primary and secondary ("You have exceeded a secondary rate limit")
            # limits, plus the older "abuse detection mechanism" wording for the latter.
            if "rate limit" in lowered or "abuse detection" in lowered:
                return True
        return False

    @staticmethod
    def _extract_error_message(response: httpx.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict) and "message" in body:
                return str(body["message"])
        except ValueError:
            pass
        return response.reason_phrase or f"HTTP {response.status_code}"

    @staticmethod
    def _parse_int_header(value: str | None) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def _decode_base64_text(self, encoded_content: str, status_code: int) -> str:
        try:
            normalized = encoded_content.replace("\n", "").replace("\r", "")
            raw_bytes = base64.b64decode(normalized, validate=True)
            return raw_bytes.decode("utf-8", errors="replace")
        except (binascii.Error, ValueError) as exc:
            raise InvalidResponseError(
                "Failed to decode base64-encoded GitHub README content.",
                provider=self.provider_name,
                status_code=status_code,
            ) from exc

    @staticmethod
    def _validate_segment(value: str, field_name: str) -> str:
        cleaned = value.strip() if value else ""
        if not cleaned or "/" in cleaned:
            raise ValueError(f"Invalid GitHub {field_name}: {value!r}")
        return cleaned

    @staticmethod
    def _validate_file_path(path: str) -> str:
        cleaned = path.strip() if path else ""
        parts = cleaned.split("/")
        if not cleaned or cleaned.startswith("/") or any(p in ("", ".", "..") for p in parts):
            raise ValueError(f"Invalid GitHub file path: {path!r}")
        return cleaned

    @staticmethod
    def _parse_repository(data: dict[str, Any]) -> GitHubRepository:
        owner_data = data.get("owner") or {}
        full_name = str(data.get("full_name", ""))
        owner_login = owner_data.get("login") or (
            full_name.split("/", 1)[0] if "/" in full_name else ""
        )
        topics = [str(topic) for topic in (data.get("topics") or []) if isinstance(topic, str)]
        return GitHubRepository(
            id=int(data["id"]),
            name=str(data["name"]),
            full_name=full_name,
            owner=str(owner_login),
            description=data.get("description"),
            html_url=str(data.get("html_url", "")),
            language=data.get("language"),
            topics=topics,
            stargazers_count=int(data.get("stargazers_count", 0)),
            forks_count=int(data.get("forks_count", 0)),
            open_issues_count=int(data.get("open_issues_count", 0)),
            size=int(data.get("size", 0)),
            is_fork=bool(data.get("fork", False)),
            is_archived=bool(data.get("archived", False)),
            is_disabled=bool(data.get("disabled", False)),
            default_branch=str(data.get("default_branch", "main")),
            pushed_at=data.get("pushed_at"),
            updated_at=data.get("updated_at"),
        )
