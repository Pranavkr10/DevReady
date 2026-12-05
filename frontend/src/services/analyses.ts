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
 * Real analysis service.
 *
 * The backend has no endpoint that takes a GitHub username and runs the
 * whole analysis. The only matching endpoint, POST /analyses/match, needs
 * repositories the caller has already fetched. Until that exists this
 * fails honestly instead of inventing behaviour.
 */
export async function runAnalysis(request: AnalysisRequest): Promise<AnalysisResult> {
  void request;
  throw new EndpointUnavailableError(
    "The DevReady API doesn't have an endpoint that analyzes a GitHub username yet.",
  );
}

/** POST /api/v1/analyses/match — exists today; needs pre-fetched repositories. */
export async function matchProfile(request: MatchRequest): Promise<MatchResponse> {
  const { data } = await api.post<MatchResponse>("/analyses/match", request);
  return data;
}
