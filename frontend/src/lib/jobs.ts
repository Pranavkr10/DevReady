import type { JobPosting } from "@/types/api";

const k = (n: number) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));

/** The API gives no currency, so none is shown. */
export function formatSalary(job: Pick<JobPosting, "salary_min" | "salary_max">): string | null {
  const { salary_min: lo, salary_max: hi } = job;
  if (lo !== null && hi !== null) return lo === hi ? k(lo) : `${k(lo)}–${k(hi)}`;
  if (lo !== null) return `from ${k(lo)}`;
  if (hi !== null) return `up to ${k(hi)}`;
  return null;
}

/** "3d ago" from published_at, or "seen 8d ago" when the source gave no date. */
export function postedLabel(job: Pick<JobPosting, "published_at" | "first_seen_at">, now = new Date()): string {
  const iso = job.published_at ?? job.first_seen_at;
  const days = Math.max(0, Math.floor((now.getTime() - Date.parse(iso)) / 86_400_000));
  const rel = days === 0 ? "today" : `${days}d ago`;
  return job.published_at ? rel : `seen ${rel}`;
}

export function locationLabel(job: Pick<JobPosting, "location" | "is_remote">): string {
  const loc = job.location?.trim();
  if (!loc) return job.is_remote ? "Remote" : "location not listed";
  return job.is_remote && !/remote/i.test(loc) ? `${loc} · Remote` : loc;
}
