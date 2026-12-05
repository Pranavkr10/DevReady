import { isMockMode } from "@/lib/env";
import * as realAnalyses from "./analyses";
import * as realHistory from "./history";
import * as realJobs from "./jobs";
import * as realProfile from "./profile";
import * as mockAnalyses from "./mock/analyses";
import * as mockHistory from "./mock/history";
import * as mockJobs from "./mock/jobs";
import * as mockProfile from "./mock/profile";
import type { AnalysisService, HistoryService, JobsService, ProfileService } from "./types";

/** The one place that decides mock vs real. Hooks call this; components never do. */
export function getAnalysisService(): AnalysisService {
  return isMockMode() ? mockAnalyses : realAnalyses;
}

export function getHistoryService(): HistoryService {
  return isMockMode() ? mockHistory : realHistory;
}

/** Jobs has a real endpoint today; mocks only stand in when the flag is on. */
export function getJobsService(): JobsService {
  return isMockMode() ? mockJobs : realJobs;
}

export function getProfileService(): ProfileService {
  return isMockMode() ? mockProfile : realProfile;
}
