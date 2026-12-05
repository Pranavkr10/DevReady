import { useQuery } from "@tanstack/react-query";
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";

export const LATEST_ANALYSIS_KEY = ["latest-analysis"] as const;

export interface LatestAnalysis {
  request: AnalysisRequest;
  result: AnalysisResult;
}

/**
 * The last analysis finished in this session, shared through the query
 * cache (written by useAnalysisRun). Never fetched: null until a run ends.
 */
export function useLatestAnalysis(): LatestAnalysis | null {
  const { data } = useQuery<LatestAnalysis | null>({
    queryKey: LATEST_ANALYSIS_KEY,
    queryFn: () => null,
    enabled: false,
    staleTime: Infinity,
  });
  return data ?? null;
}
