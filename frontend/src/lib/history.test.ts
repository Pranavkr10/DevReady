import { describe, expect, it } from "vitest";
import { fromAnalysisRequest, toAnalysisRequest, DEFAULT_FORM_VALUES } from "./analysisForm";
import { formatRunTime, scoreDelta } from "./history";
import { seedRuns } from "@/mocks/history";

const now = new Date("2026-12-05T12:00:00Z");

describe("scoreDelta", () => {
  const runs = seedRuns(now);
  it("compares with the next older scored run for the same user and role", () => {
    const d = scoreDelta(runs, 0)!;
    expect(d.delta).toBe(4);
    expect(d.previous.id).toBe("6e1c44b7");
    expect(d.filtersChanged).toBe(true);
    expect(d.matcherChanged).toBe(false);
  });
  it("is null when there's nothing comparable or no score", () => {
    expect(scoreDelta(runs, 1)).toBeNull();
    expect(scoreDelta(runs, 2)).toBeNull();
    expect(scoreDelta(runs, 4)).toBeNull();
  });
});

describe("fromAnalysisRequest", () => {
  it("round-trips the form, keeping the posting window as a length", () => {
    const values = { ...DEFAULT_FORM_VALUES, username: "octocat", remoteOnly: true, location: "Berlin", minSalary: "60000", postedWithinDays: 14 as const };
    const madeAt = new Date("2026-11-20T09:00:00Z");
    expect(fromAnalysisRequest(toAnalysisRequest(values, madeAt), madeAt)).toEqual(values);
  });
  it("falls back to a custom role for labels outside the presets", () => {
    const req = toAnalysisRequest({ ...DEFAULT_FORM_VALUES, username: "a", rolePreset: "other", customRole: "SRE" }, now);
    expect(fromAnalysisRequest(req, now)).toMatchObject({ rolePreset: "other", customRole: "SRE" });
  });
});

describe("formatRunTime", () => {
  it("uses clock time today and short relative time before", () => {
    expect(formatRunTime("2026-12-05T09:30:00", new Date("2026-12-05T12:00:00"))).toBe("09:30");
    expect(formatRunTime("2026-12-03T09:30:00Z", now)).toBe("2d ago");
    expect(formatRunTime("2026-11-14T09:30:00Z", now)).toBe("3w ago");
  });
});
