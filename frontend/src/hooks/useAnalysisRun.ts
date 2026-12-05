import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { RunStatus } from "@/components/interaction";
import { getAnalysisService } from "@/services";
import { describeApiError } from "@/services/api";
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";
import { LATEST_ANALYSIS_KEY, type LatestAnalysis } from "./useLatestAnalysis";
import { RUNS_QUERY_KEY } from "./useRunHistory";

export type AnalysisRunState = "idle" | "loading" | "success" | "empty" | "error";

const isEmptyResult = (r: AnalysisResult) =>
  r.readiness.status === "insufficient_evidence" || r.match.matches.length === 0;

/**
 * Owns the whole analysis lifecycle. Pages read `state` and pick the
 * primitive variant; they never call a service. Runs are never optimistic.
 */
export function useAnalysisRun() {
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (request: AnalysisRequest) => getAnalysisService().runAnalysis(request),
    // Jobs reads this to score postings against the latest evidence.
    onSuccess: (result, request) =>
      queryClient.setQueryData<LatestAnalysis>(LATEST_ANALYSIS_KEY, { request, result }),
    // A finished run (either way) may now be in History.
    onSettled: () => queryClient.invalidateQueries({ queryKey: RUNS_QUERY_KEY }),
  });

  const state: AnalysisRunState = mutation.isPending
    ? "loading"
    : mutation.isError
      ? "error"
      : mutation.data
        ? isEmptyResult(mutation.data)
          ? "empty"
          : "success"
        : "idle";

  /**
   * What the client actually knows. A synchronous request only tells us it
   * is in flight ("running") and then done or failed — never sub-stages.
   */
  const runStatus: RunStatus | null =
    state === "loading" ? "running" : state === "error" ? "failed" : state === "idle" ? null : "complete";

  return {
    state,
    runStatus,
    result: mutation.data ?? null,
    error: mutation.isError ? describeApiError(mutation.error) : null,
    request: mutation.variables ?? null,
    run: (request: AnalysisRequest) => mutation.mutate(request),
    retry: () => mutation.variables && mutation.mutate(mutation.variables),
  };
}
