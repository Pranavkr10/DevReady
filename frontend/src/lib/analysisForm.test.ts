import { describe, expect, it } from "vitest";
import type { AnalysisFormValues } from "@/types/analysis";
import {
  countAdvancedFilters,
  DEFAULT_FORM_VALUES,
  toAnalysisFilters,
  relaxFilters,
  summarizeFilters,
  toAnalysisRequest,
  validateAnalysisForm,
} from "./analysisForm";

const form = (overrides: Partial<AnalysisFormValues> = {}): AnalysisFormValues => ({
  ...DEFAULT_FORM_VALUES,
  username: "octocat",
  ...overrides,
});

describe("validateAnalysisForm", () => {
  it("accepts a valid default form", () => {
    expect(validateAnalysisForm(form())).toEqual({});
  });

  it.each([
    ["", "Enter a GitHub username."],
    ["-bad", expect.stringContaining("single hyphens")],
    ["bad-", expect.stringContaining("single hyphens")],
    ["a--b", expect.stringContaining("single hyphens")],
    ["a".repeat(40), expect.stringContaining("max 39")],
  ])("rejects username %j", (username, message) => {
    expect(validateAnalysisForm(form({ username })).username).toEqual(message);
  });

  it("accepts a leading @ and surrounding spaces", () => {
    expect(validateAnalysisForm(form({ username: " @octo-cat " })).username).toBeUndefined();
  });

  it("requires a custom role only when Other is chosen", () => {
    expect(validateAnalysisForm(form({ rolePreset: "other" })).customRole).toBeDefined();
    expect(validateAnalysisForm(form({ rolePreset: "other", customRole: "SRE" })).customRole).toBeUndefined();
    expect(validateAnalysisForm(form({ rolePreset: "backend" })).customRole).toBeUndefined();
  });

  it.each(["-1", "12.5", "abc", "2000000"])("rejects salary %j", (minSalary) => {
    expect(validateAnalysisForm(form({ minSalary })).minSalary).toBeDefined();
  });

  it("treats a blank salary as no minimum", () => {
    expect(validateAnalysisForm(form({ minSalary: "  " })).minSalary).toBeUndefined();
  });
});

describe("toAnalysisFilters", () => {
  const now = new Date("2026-12-05T10:00:00Z");

  it("omits unset filters and computes published_after", () => {
    expect(toAnalysisFilters(form({ postedWithinDays: 7 }), now)).toEqual({
      published_after: "2026-11-28",
    });
  });

  it("maps every set filter to the proposed contract", () => {
    const filters = toAnalysisFilters(
      form({
        remoteOnly: true,
        location: " Germany ",
        employmentType: "full-time",
        minSalary: "50000",
        postedWithinDays: 7,
      }),
      now,
    );
    expect(filters).toEqual({
      is_remote: true,
      location: "Germany",
      employment_types: ["full-time"],
      salary_min: 50000,
      published_after: "2026-11-28",
    });
  });
});

describe("toAnalysisRequest", () => {
  it("normalises the username and resolves the role label", () => {
    const req = toAnalysisRequest(form({ username: "@octocat", rolePreset: "other", customRole: " SRE " }));
    expect(req.username).toBe("octocat");
    expect(req.target_role).toBe("SRE");
    expect(req.include_issues_and_prs).toBe(true);
  });
});

describe("countAdvancedFilters", () => {
  it("counts only filters that differ from defaults", () => {
    expect(countAdvancedFilters(form())).toBe(0);
    expect(countAdvancedFilters(form({ remoteOnly: true, postedWithinDays: 7 }))).toBe(2);
  });
});

describe("relaxFilters", () => {
  it("loosens the most restrictive filter first", () => {
    const r = relaxFilters({ salary_min: 50000, location: "Berlin", published_after: "2026-11-28" });
    expect(r?.label).toBe("Remove the salary minimum");
    expect(r?.filters).toEqual({ location: "Berlin", published_after: "2026-11-28" });
  });

  it("returns null when only the date window is set", () => {
    expect(relaxFilters({ published_after: "2026-11-28" })).toBeNull();
  });
});

describe("summarizeFilters", () => {
  it("renders a compact mono summary", () => {
    const now = new Date("2026-12-05T18:00:00Z");
    expect(
      summarizeFilters({ is_remote: true, location: "Germany", salary_min: 50000, published_after: "2026-11-28" }, now),
    ).toEqual(["remote", "Germany", "≥50k", "≤7d"]);
  });
});
