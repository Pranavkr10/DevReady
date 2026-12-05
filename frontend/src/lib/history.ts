import type { AnalysisRunSummary } from "@/types/history";
import { summarizeFilters } from "./analysisForm";

export interface ScoreDelta {
  delta: number;
  previous: AnalysisRunSummary;
  /** Scores from different matcher versions aren't directly comparable. */
  matcherChanged: boolean;
  /** Different filters score against a different set of jobs. */
  filtersChanged: boolean;
}

/** A run's filters as asked, with the posting window measured from when it ran. */
export function runFilters(r: AnalysisRunSummary): string[] {
  return summarizeFilters(r.request.filters, new Date(r.created_at));
}

const scoreOf = (r: AnalysisRunSummary) => (r.readiness?.status === "scored" ? r.readiness.score : null);

/**
 * Change against the next older scored run for the same username and target
 * role. Derived from the list alone; null when there's nothing comparable.
 */
export function scoreDelta(runs: AnalysisRunSummary[], index: number): ScoreDelta | null {
  const run = runs[index];
  const score = scoreOf(run);
  if (score === null) return null;
  const previous = runs
    .slice(index + 1)
    .find(
      (r) =>
        scoreOf(r) !== null &&
        r.request.username === run.request.username &&
        r.request.target_role === run.request.target_role,
    );
  if (!previous) return null;
  return {
    delta: Math.round((score - scoreOf(previous)!) * 10) / 10,
    previous,
    matcherChanged: previous.stats?.matcher_version !== run.stats?.matcher_version,
    filtersChanged: runFilters(previous).join() !== runFilters(run).join(),
  };
}

/** "14:08" for today, otherwise "2d ago" / "3w ago". */
export function formatRunTime(iso: string, now = new Date()): string {
  const t = new Date(iso);
  if (t.toDateString() === now.toDateString())
    return t.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const days = Math.max(1, Math.floor((now.getTime() - t.getTime()) / 86_400_000));
  if (days < 14) return `${days}d ago`;
  if (days < 60) return `${Math.floor(days / 7)}w ago`;
  return `${Math.floor(days / 30)}mo ago`;
}

export const runLabel = (r: AnalysisRunSummary) => `run.${r.id.slice(0, 4)}`;
