import type { CacheStatus } from "./analysis";

/**
 * PROPOSED contracts for the Profile tab.
 *
 * The backend has no profile endpoint yet (app/api/v1/profiles.py is only a
 * docstring). Every field below already exists server-side, in the GitHub
 * client (GitHubUser, GitHubRepository), the analyzer (RepoSummary,
 * GitHubProfileAnalysis) or the snapshot models (ProfileSnapshot); this file
 * only proposes how they'd be returned together. Define it in Pydantic
 * before wiring the tab to a real endpoint.
 */

export type ActivityStatus = "active" | "dormant" | "unknown";

/** GitHubUser */
export interface GitHubUserSummary {
  login: string;
  name: string | null;
  avatar_url: string | null;
  html_url: string;
  bio: string | null;
  company: string | null;
  location: string | null;
  public_repos: number;
  followers: number;
  following: number;
  created_at: string | null;
}

/** GitHubRepository metadata + the analyzer's RepoSummary for eligible repos. */
export interface ProfileRepo {
  name: string;
  html_url: string;
  description: string | null;
  /** GitHubRepository.language */
  language: string | null;
  topics: string[];
  stargazers_count: number;
  forks_count: number;
  /**
   * Not returned by the API: it already leaves out forks, archived and empty
   * repositories. Kept optional for mock data that shows skipped repos.
   */
  /** KB, as GitHub reports it; 0 means empty. */
  size?: number;
  is_fork?: boolean;
  is_archived?: boolean;
  pushed_at: string | null;
  /** RepoSummary fields; null for repos the analyzer skips (forks, archived, empty). */
  analysis: {
    days_since_push: number | null;
    activity_status: ActivityStatus;
    activity_weight: number;
    /** Language bytes after sanitising. */
    languages: Record<string, number>;
    detected_skills: string[];
    open_issue_count: number;
  } | null;
}

/** GET /api/v1/profiles/{username} (ProfileOverviewResponse in backend/app/schemas/profiles.py). */
export interface ProfileOverview {
  user: GitHubUserSummary;
  /** ProfileSnapshot.fetched_at */
  fetched_at: string;
  /** fresh = fetched now; cached = within PROFILE_CACHE_TTL_MINUTES; stale = fallback after a GitHub failure. */
  cache_status: CacheStatus;
  /** Whether open issues were fetched with this snapshot. */
  include_issues?: boolean;
  /** ProfileSnapshot.is_partial: some repositories couldn't be fetched. */
  is_partial: boolean;
  attempted_repo_count: number;
  /** GitHubProfileAnalysis.language_distribution: bytes per language over analyzed repos. */
  language_distribution: Record<string, number>;
  /** Days since the most recent push (not an exact commit time). */
  commit_recency_days: number | null;
  repos: ProfileRepo[];
}

export interface ProfileParams {
  /** Ignore the profile cache and fetch from GitHub again. */
  refresh?: boolean;
}
