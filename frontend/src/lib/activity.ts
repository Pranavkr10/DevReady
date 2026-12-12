import type { ActivityStatus, ProfileRepo } from "@/types/profile";

/** Mirrors _compute_activity_metrics in backend/app/services/github_analyzer.py (90-day active window). */
export function activityFor(days: number | null): { activity_status: ActivityStatus; activity_weight: number } {
  if (days === null) return { activity_status: "unknown", activity_weight: 0.3 };
  if (days <= 90) return { activity_status: "active", activity_weight: days <= 30 ? 1 : 0.85 };
  return { activity_status: "dormant", activity_weight: days <= 365 ? 0.45 : 0.2 };
}

/** Why the analyzer skips a repository (GitHubRepository.is_eligible), or null. */
export function skipReason(r: { is_fork?: boolean; is_archived?: boolean; size?: number }): string | null {
  if (r.is_fork) return "fork";
  if (r.is_archived) return "archived";
  if (r.size === 0) return "empty";
  return null;
}

/** "3d", "7w", "8mo", "2y" */
export function shortAge(days: number): string {
  if (days < 14) return `${days}d`;
  if (days < 60) return `${Math.floor(days / 7)}w`;
  if (days < 730) return `${Math.floor(days / 30)}mo`;
  return `${Math.floor(days / 365)}y`;
}

/** Analyzed repositories by last push, then the ones the analyzer skips. */
export function sortRepos(repos: ProfileRepo[]): ProfileRepo[] {
  const t = (r: ProfileRepo) => (r.pushed_at ? Date.parse(r.pushed_at) : 0);
  return [...repos].sort((a, b) => Number(!a.analysis) - Number(!b.analysis) || t(b) - t(a) || a.name.localeCompare(b.name));
}
