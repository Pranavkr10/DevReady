import type { RunStatus } from "@/components/interaction";
import type { AnalysisRequest, Readiness } from "./analysis";

/**
 * PROPOSED contracts for the History tab.
 *
 * The backend doesn't store analysis runs yet (persisted runs arrive with
 * backend Phase 5.4.6). These shapes let the UI be built against mock data;
 * each must be defined and validated with Pydantic before the tab is wired
 * to a real endpoint.
 */

/** Proposed list item for GET /api/v1/analyses (not served today). */
export interface AnalysisRunSummary {
  id: string;
  /** When the run was submitted (ISO-8601). */
  created_at: string;
  status: RunStatus;
  /** Exactly what was asked, so the run can be re-run. */
  request: AnalysisRequest;
  /** null while running, after a failure, or with insufficient evidence. */
  readiness: Readiness | null;
  /** Set when status is "failed". */
  error: string | null;
  /** Set when status is "complete". */
  stats: {
    matcher_version: string;
    total_jobs_evaluated: number;
    jobs_excluded: number;
    matches_returned: number;
  } | null;
}

/** Proposed paged response, mirroring JobList's shape. */
export interface AnalysisRunList {
  items: AnalysisRunSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface RunListParams {
  /** 1–100, default 20 */
  limit?: number;
  /** >= 0, default 0 */
  offset?: number;
}

/** Router state History sends to Analyze to re-run a saved run (client-only). */
export interface RerunState {
  rerun: { request: AnalysisRequest; madeAt: string };
}

/** Router state the Welcome page sends to Analyze to pre-fill the username (client-only). */
export interface PrefillState {
  prefill: { username: string };
}
