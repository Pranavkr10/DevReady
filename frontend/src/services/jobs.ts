import type { JobList, JobListParams } from "@/types/api";
import { api } from "./api";

/** GET /api/v1/jobs — stored postings only; never hits external feeds. */
export async function listJobs(params: JobListParams = {}): Promise<JobList> {
  const { data } = await api.get<JobList>("/jobs", { params });
  return data;
}
