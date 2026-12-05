import type { JobList, JobListParams } from "@/types/api";
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";
import type { AnalysisRunList, RunListParams } from "@/types/history";
import type { ProfileOverview, ProfileParams } from "@/types/profile";

/**
 * Service contracts. Real (src/services/*.ts) and mock
 * (src/services/mock/*.ts) implementations share these signatures exactly,
 * so swapping one for the other never touches a component.
 */
export interface AnalysisService {
  runAnalysis(request: AnalysisRequest): Promise<AnalysisResult>;
}

export interface HistoryService {
  listRuns(params?: RunListParams): Promise<AnalysisRunList>;
}

export interface JobsService {
  listJobs(params?: JobListParams): Promise<JobList>;
}

export interface ProfileService {
  getProfile(username: string, params?: ProfileParams): Promise<ProfileOverview>;
}
