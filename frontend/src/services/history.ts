import type { AnalysisRunList, RunListParams } from "@/types/history";
import { EndpointUnavailableError } from "./analyses";

/**
 * Real history service.
 *
 * The backend doesn't persist analysis runs yet, so there is nothing to
 * list. This fails honestly instead of inventing an endpoint.
 */
export async function listRuns(params?: RunListParams): Promise<AnalysisRunList> {
  void params;
  throw new EndpointUnavailableError("The DevReady API doesn't store analysis runs yet.");
}
