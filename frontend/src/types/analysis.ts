import type { MatchResponse } from "./api";

/**
 * PROPOSED contracts for the Analyze flow.
 *
 * Nothing in this file is served by the backend yet. The shapes follow the
 * frontend plan so the UI can be built against mock data; each must be
 * defined and validated with Pydantic before the form is wired to a real
 * endpoint (Frontend Phase 4).
 */

export type EmploymentType = "full-time" | "part-time" | "contract" | "internship";

export type PostedWithinDays = 7 | 14 | 30;

/** Raw state of the Analyze form. */
export interface AnalysisFormValues {
  username: string;
  /** A preset id, or "other" to use `customRole`. */
  rolePreset: string;
  customRole: string;
  remoteOnly: boolean;
  location: string;
  employmentType: EmploymentType | "";
  /** Kept as text so an empty field means "no minimum". */
  minSalary: string;
  postedWithinDays: PostedWithinDays;
  includeIssuesAndPrs: boolean;
}

/** Proposed shared filter contract (see plan §6). Unset filters are omitted. */
export interface AnalysisFilters {
  is_remote?: boolean;
  location?: string;
  employment_types?: EmploymentType[];
  salary_min?: number;
  /** YYYY-MM-DD */
  published_after: string;
}

/** Proposed request body for starting an analysis. */
export interface AnalysisRequest {
  username: string;
  target_role: string;
  include_issues_and_prs: boolean;
  filters: AnalysisFilters;
}

export type CacheStatus = "fresh" | "cached" | "stale";

/** Proposed run metadata shown above the results. */
export interface AnalysisMeta {
  cache_status: CacheStatus;
  /** When the GitHub snapshot was fetched (ISO-8601). */
  profile_fetched_at: string;
  target_role: string;
  matcher_version: string;
  /** Active jobs removed by the filters before scoring. */
  jobs_excluded: number;
  /** Filters sent but not supported by the API yet, so they had no effect. */
  ignored_filters?: string[];
}

/**
 * Proposed readiness block. `score` is null when evidence is insufficient:
 * the UI must say so instead of showing 0.
 */
export type Readiness =
  | { status: "scored"; score: number }
  | {
      status: "insufficient_evidence";
      score: null;
      /** Exactly what was found, e.g. "1 repository, no README or manifest". */
      reason: string;
      /** The minimum evidence needed for a score. */
      threshold: string;
    };

/**
 * What the Analyze page renders. `match` is the real MatchResponse shape;
 * `meta` and `readiness` are proposed additions.
 */
export interface AnalysisResult {
  meta: AnalysisMeta;
  readiness: Readiness;
  match: MatchResponse;
}

