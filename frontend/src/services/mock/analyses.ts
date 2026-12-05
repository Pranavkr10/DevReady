/**
 * MOCK analysis service — same signature as src/services/analyses.ts.
 * Data comes from src/mocks; the scenario is chosen in the dev picker.
 */
import { buildMockResult, getMockScenario } from "@/mocks/analysis";
import { recordMockRun } from "@/mocks/history";
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";

export const mockConfig = { delayMs: 2200 };

export async function runAnalysis(request: AnalysisRequest): Promise<AnalysisResult> {
  const scenario = getMockScenario();
  await new Promise((resolve) => setTimeout(resolve, mockConfig.delayMs));
  if (scenario === "error") {
    const error = "GitHub rate limit reached and no cached snapshot is available.";
    recordMockRun(request, { error });
    throw new Error(error);
  }
  const result = buildMockResult(scenario, request);
  recordMockRun(request, { result });
  return result;
}
