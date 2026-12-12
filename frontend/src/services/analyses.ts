import type { MatchRequest, MatchResponse } from "@/types/api";
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";
import { api } from "./api";

/** Thrown when the UI needs an endpoint the backend doesn't have yet. */
export class EndpointUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "EndpointUnavailableError";
  }
}

/**
 * A first analysis fetches the GitHub profile (dozens of GitHub calls), and a
 * sleeping Render instance takes about a minute to wake, so allow more than
 * the client's default 30 seconds.
 */
const ANALYSIS_TIMEOUT_MS = 120_000;

/** POST /api/v1/analyses/github — fetch (or reuse) the profile and rank stored jobs. */
export async function runAnalysis(request: AnalysisRequest): Promise<AnalysisResult> {
  const { data } = await api.post<AnalysisResult>("/analyses/github", request, {
    timeout: ANALYSIS_TIMEOUT_MS,
  });
  return data;
}

/** POST /api/v1/analyses/match — needs pre-fetched repositories. */
export async function matchProfile(request: MatchRequest): Promise<MatchResponse> {
  const { data } = await api.post<MatchResponse>("/analyses/match", request);
  return data;
}
