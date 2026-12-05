/**
 * MOCK history service — same signature as src/services/history.ts.
 * Data comes from src/mocks; the scenario is chosen in the dev picker.
 */
import { getHistoryScenario, getMockRuns } from "@/mocks/history";
import type { AnalysisRunList, RunListParams } from "@/types/history";

export const mockHistoryConfig = { delayMs: 600 };

export async function listRuns({ limit = 20, offset = 0 }: RunListParams = {}): Promise<AnalysisRunList> {
  const scenario = getHistoryScenario();
  await new Promise((resolve) => setTimeout(resolve, mockHistoryConfig.delayMs));
  if (scenario === "error") throw new Error("Couldn't load saved runs. The history service timed out.");
  const all = scenario === "empty" ? [] : getMockRuns();
  return { items: all.slice(offset, offset + limit), total: all.length, limit, offset };
}
