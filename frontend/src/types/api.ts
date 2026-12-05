/**
 * Contracts served by the backend TODAY.
 *
 * Mirrors backend/app/schemas/jobs.py field for field. Change these only
 * when that file changes; never add fields the backend does not return.
 * Datetimes arrive as ISO-8601 strings; UUIDs as strings.
 */

/** GET /api/v1/jobs item — JobPostingResponse */
export interface JobPosting {
  id: string;
  external_id: string;
  source: string;
  title: string;
  company: string;
  location: string | null;
  is_remote: boolean;
  employment_types: string[];
  description_clean: string;
  url: string;
  source_url: string | null;
  tags: string[];
  required_skills: string[];
  preferred_skills: string[];
  salary_min: number | null;
  salary_max: number | null;
  published_at: string | null;
  first_seen_at: string;
  last_seen_at: string;
  expires_at: string;
  is_expired: boolean;
}

/** GET /api/v1/jobs — JobListResponse */
export interface JobList {
  items: JobPosting[];
  total: number;
  limit: number;
  offset: number;
}

/** Query parameters GET /api/v1/jobs accepts today. */
export interface JobListParams {
  include_expired?: boolean;
  keyword?: string;
  location?: string;
  remote?: boolean;
  /** 1–100, default 20 */
  limit?: number;
  /** >= 0, default 0 */
  offset?: number;
}

/** RepoInputPayload */
export interface RepoInput {
  name: string;
  pushed_at?: string | null;
  primary_language?: string | null;
  languages?: Record<string, number>;
  readme?: string | null;
  requirements_txt?: string | null;
  package_json?: string | null;
  issues?: Record<string, unknown>[];
  latest_commit_at?: string | null;
}

/** POST /api/v1/analyses/match — MatchRequest */
export interface MatchRequest {
  username: string;
  repositories: RepoInput[];
  keyword?: string | null;
  location?: string | null;
  remote?: boolean | null;
  /** 1–100, default 20 */
  limit?: number;
  weights?: { overlap: number; recency: number; tfidf: number } | null;
}

/** EvidenceItemResponse */
export interface EvidenceItem {
  repo_name: string;
  source: string;
  filename: string | null;
  pushed_at: string | null;
  days_since_push: number | null;
  activity_status: string;
  activity_weight: number;
}

/** MatchedJobResponse */
export interface MatchedJob {
  job_id: string;
  title: string;
  company: string;
  location: string | null;
  is_remote: boolean;
  url: string;
  source: string;
  source_url: string | null;
  /** 0–100 */
  match_score: number;
  /** 0–1: weighted coverage (required x1.0, preferred x0.5) */
  overlap_score: number;
  /** 0–1: shown for transparency only, not used for ranking */
  jaccard: number;
  recency_bonus: number;
  tfidf_similarity: number;
  matched_skills: string[];
  missing_required_skills: string[];
  missing_preferred_skills: string[];
  evidence: Record<string, EvidenceItem[]>;
}

/** MatchResponse */
export interface MatchResponse {
  username: string;
  demonstrated_skills: string[];
  total_jobs_evaluated: number;
  matches: MatchedJob[];
}
