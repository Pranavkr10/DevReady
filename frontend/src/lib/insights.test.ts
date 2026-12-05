import { describe, expect, it } from "vitest";
import type { MatchedJob, MatchResponse } from "@/types/api";
import { deriveDemonstratedSkills, deriveSkillGaps } from "./insights";

const job = (id: string, partial: Partial<MatchedJob>): MatchedJob => ({
  job_id: id,
  title: "t",
  company: "c",
  location: null,
  is_remote: false,
  url: "https://example.com",
  source: "arbeitnow",
  source_url: null,
  match_score: 50,
  overlap_score: 0.5,
  jaccard: 0.3,
  recency_bonus: 1,
  tfidf_similarity: 0.1,
  matched_skills: [],
  missing_required_skills: [],
  missing_preferred_skills: [],
  evidence: {},
  ...partial,
});

const evidence = (repo: string, weight: number) => ({
  repo_name: repo,
  source: "manifest",
  filename: null,
  pushed_at: null,
  days_since_push: null,
  activity_status: "active",
  activity_weight: weight,
});

describe("deriveSkillGaps", () => {
  it("ranks required gaps above preferred ones and counts each job once", () => {
    const match: MatchResponse = {
      username: "u",
      demonstrated_skills: [],
      total_jobs_evaluated: 3,
      matches: [
        job("1", { missing_required_skills: ["AWS", "AWS"], missing_preferred_skills: ["Go"] }),
        job("2", { missing_required_skills: ["AWS"], missing_preferred_skills: ["Go"] }),
        job("3", { missing_preferred_skills: ["Go", "Rust"] }),
      ],
    };
    const gaps = deriveSkillGaps(match);
    expect(gaps.map((g) => [g.skill, g.requiredBy.length, g.preferredBy.length])).toEqual([
      ["AWS", 2, 0],
      ["Go", 0, 3],
      ["Rust", 0, 1],
    ]);
    expect(gaps[0].requiredBy).toEqual(["t · c", "t · c"]);
    expect(gaps[0].outOf).toBe(3);
  });

  it("returns nothing when there are no matches", () => {
    expect(
      deriveSkillGaps({ username: "u", demonstrated_skills: [], total_jobs_evaluated: 0, matches: [] }),
    ).toEqual([]);
  });
});

describe("deriveDemonstratedSkills", () => {
  it("dedupes repositories per skill and keeps skills without evidence", () => {
    const match: MatchResponse = {
      username: "u",
      demonstrated_skills: ["Python", "Git"],
      total_jobs_evaluated: 2,
      matches: [
        job("1", { evidence: { Python: [evidence("api", 0.4), evidence("cli", 1)] } }),
        job("2", { evidence: { Python: [evidence("api", 1)] } }),
      ],
    };
    const result = deriveDemonstratedSkills(match);
    expect(result.map((s) => s.skill)).toEqual(["Python", "Git"]);
    expect(result[0].evidence.map((e) => e.repo_name)).toEqual(["api", "cli"]);
    expect(result[0].strength).toBe(2);
    expect(result[1].evidence).toEqual([]);
    expect(result[1].strength).toBe(0);
  });
});
