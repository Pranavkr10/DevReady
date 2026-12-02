"""External API client adapters."""

from app.clients.github_client import (
    GitHubClient,
    GitHubCommit,
    GitHubIssue,
    GitHubRepository,
    GitHubRepositoryDetails,
    GitHubUser,
)
from app.clients.job_api_client import (
    ArbeitnowJobClient,
    JobAPIClient,
    JobSearchPage,
    RawJobPosting,
)

__all__ = [
    "ArbeitnowJobClient",
    "GitHubClient",
    "GitHubCommit",
    "GitHubIssue",
    "GitHubRepository",
    "GitHubRepositoryDetails",
    "GitHubUser",
    "JobAPIClient",
    "JobSearchPage",
    "RawJobPosting",
]
