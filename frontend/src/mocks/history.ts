/**
 * MOCK DATA — not a real API. Run history for the History tab until the
 * backend persists runs. Mock Analyze runs in this session are added here
 * too (by the mock service only), so the two tabs tell one story.
 */
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";
import type { AnalysisRunSummary } from "@/types/history";

export type HistoryScenario = "runs" | "empty" | "error";

export const HISTORY_SCENARIOS: { value: HistoryScenario; label: string }[] = [
  { value: "runs", label: "Saved runs" },
  { value: "empty", label: "No runs yet" },
  { value: "error", label: "Request fails" },
];

let currentScenario: HistoryScenario = "runs";
export const getHistoryScenario = (): HistoryScenario => currentScenario;
export const setHistoryScenario = (s: HistoryScenario): void => {
  currentScenario = s;
};

const DAY = 24 * 3600_000;
const ago = (ms: number, now: Date) => new Date(now.getTime() - ms).toISOString();
const isoDate = (ms: number, now: Date) => ago(ms, now).slice(0, 10);

function request(username: string, role: string, daysAgo: number, now: Date, extra: Partial<AnalysisRequest["filters"]> = {}): AnalysisRequest {
  return {
    username,
    target_role: role,
    include_issues_and_prs: true,
    filters: { published_after: isoDate((daysAgo + 30) * DAY, now), ...extra },
  };
}

const stats = (evaluated: number, excluded: number, matches: number) => ({
  matcher_version: "lexical-v1 (mock)",
  total_jobs_evaluated: evaluated,
  jobs_excluded: excluded,
  matches_returned: matches,
});

/** Seed runs, newest first, relative to `now`. */
export function seedRuns(now = new Date()): AnalysisRunSummary[] {
  return [
    {
      id: "7f2a91c0",
      created_at: ago(2 * 3600_000, now),
      status: "complete",
      request: request("octocat", "Backend Engineer", 0, now),
      readiness: { status: "scored", score: 68 },
      error: null,
      stats: stats(412, 0, 6),
    },
    {
      id: "6e1c44b7",
      created_at: ago(2 * DAY, now),
      status: "complete",
      request: request("octocat", "Backend Engineer", 2, now, { is_remote: true }),
      readiness: { status: "scored", score: 64 },
      error: null,
      stats: stats(412, 188, 5),
    },
    {
      id: "5d0b13e9",
      created_at: ago(5 * DAY, now),
      status: "failed",
      request: request("octocat", "Full-Stack Engineer", 5, now),
      readiness: null,
      error: "GitHub rate limit reached and no cached snapshot is available.",
      stats: null,
    },
    {
      id: "4a9e70d2",
      created_at: ago(9 * DAY, now),
      status: "complete",
      request: request("octocat", "DevOps / Platform Engineer", 9, now, { location: "Germany" }),
      readiness: { status: "scored", score: 51 },
      error: null,
      stats: stats(398, 241, 4),
    },
    {
      id: "38c2f5aa",
      created_at: ago(16 * DAY, now),
      status: "complete",
      request: request("dotfiles-only", "Backend Engineer", 16, now),
      readiness: {
        status: "insufficient_evidence",
        score: null,
        reason: "Found 1 public repository (dotfiles) with no README, no dependency manifest and no recognised language bytes.",
        threshold: "At least one repository with a README, a requirements.txt or package.json, or recognised source code.",
      },
      error: null,
      stats: stats(405, 0, 0),
    },
  ];
}

let sessionRuns: AnalysisRunSummary[] = [];

/** Called by the mock analysis service only. */
export function recordMockRun(req: AnalysisRequest, outcome: { result: AnalysisResult } | { error: string }) {
  const id = Math.random().toString(16).slice(2, 10).padEnd(8, "0");
  const created_at = new Date().toISOString();
  sessionRuns = [
    "result" in outcome
      ? {
          id,
          created_at,
          status: "complete",
          request: req,
          readiness: outcome.result.readiness,
          error: null,
          stats: {
            matcher_version: outcome.result.meta.matcher_version,
            total_jobs_evaluated: outcome.result.match.total_jobs_evaluated,
            jobs_excluded: outcome.result.meta.jobs_excluded,
            matches_returned: outcome.result.match.matches.length,
          },
        }
      : { id, created_at, status: "failed", request: req, readiness: null, error: outcome.error, stats: null },
    ...sessionRuns,
  ];
}

export function getMockRuns(now = new Date()): AnalysisRunSummary[] {
  return [...sessionRuns, ...seedRuns(now)];
}

/** Test helper. */
export function resetMockHistory() {
  sessionRuns = [];
  currentScenario = "runs";
}
