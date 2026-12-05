/**
 * MOCK jobs service — same signature as src/services/jobs.ts, and the same
 * filter rules as JobRepository.list_postings (case-insensitive substring
 * matches; keyword searches title, company and description).
 */
import { buildMockJobs, getJobsScenario } from "@/mocks/jobs";
import type { JobList, JobListParams } from "@/types/api";

export const mockJobsConfig = { delayMs: 500 };

const has = (field: string | null, term: string) => (field ?? "").toLowerCase().includes(term.toLowerCase());

export async function listJobs({
  include_expired = false,
  keyword,
  location,
  remote,
  limit = 20,
  offset = 0,
}: JobListParams = {}): Promise<JobList> {
  const scenario = getJobsScenario();
  await new Promise((resolve) => setTimeout(resolve, mockJobsConfig.delayMs));
  if (scenario === "error") throw new Error("Can't reach the DevReady API. Check that the backend is running.");
  const kw = keyword?.trim();
  const loc = location?.trim();
  const all = (scenario === "empty" ? [] : buildMockJobs()).filter(
    (j) =>
      (include_expired || !j.is_expired) &&
      (remote === undefined || j.is_remote === remote) &&
      (!loc || has(j.location, loc)) &&
      (!kw || has(j.title, kw) || has(j.company, kw) || has(j.description_clean, kw)),
  );
  return { items: all.slice(offset, offset + limit), total: all.length, limit, offset };
}
