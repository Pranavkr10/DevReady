import { describe, expect, it } from "vitest";
import { buildMockResult } from "@/mocks/analysis";
import { scoreComponents } from "./scoring";

describe("scoreComponents", () => {
  it("adds up to the match score for every mock job", () => {
    const result = buildMockResult("success", {
      username: "u",
      target_role: "Backend Engineer",
      include_issues_and_prs: true,
      filters: { published_after: "2026-11-05" },
    });
    for (const job of result.match.matches) {
      const total = scoreComponents(job).reduce((s, p) => s + p.points, 0);
      expect(total).toBeCloseTo(job.match_score, 1);
    }
  });
});
