/**
 * MOCK DATA — not a real API. Used by the Analyze page until Frontend
 * Phase 4. Keep this module out of src/services.
 */
import type { AnalysisRequest, AnalysisResult } from "@/types/analysis";
import type { EvidenceItem, MatchedJob } from "@/types/api";

export type MockScenario = "success" | "insufficient" | "no-matches" | "error";

export const MOCK_SCENARIOS: { value: MockScenario; label: string }[] = [
  { value: "success", label: "Results" },
  { value: "insufficient", label: "Insufficient evidence" },
  { value: "no-matches", label: "No matches (with a filter set)" },
  { value: "error", label: "Request fails" },
];

let currentScenario: MockScenario = "success";
export const getMockScenario = (): MockScenario => currentScenario;
export const setMockScenario = (s: MockScenario): void => {
  currentScenario = s;
};

/** Mirrors _compute_activity_metrics in backend/app/services/github_analyzer.py. */
function activity(days: number): Pick<EvidenceItem, "activity_status" | "activity_weight"> {
  if (days <= 90) return { activity_status: "active", activity_weight: days <= 30 ? 1 : 0.85 };
  return { activity_status: "dormant", activity_weight: days <= 365 ? 0.45 : 0.2 };
}

const ev = (repo_name: string, source: "language" | "readme" | "manifest", filename: string | null, days: number): EvidenceItem => ({
  repo_name,
  source,
  filename,
  pushed_at: new Date(Date.now() - days * 86_400_000).toISOString(),
  days_since_push: days,
  ...activity(days),
});

const EVIDENCE: Record<string, EvidenceItem[]> = {
  Python: [ev("devready", "language", null, 2), ev("lpr-opencv", "language", null, 190), ev("scraper-kit", "language", null, 410)],
  FastAPI: [ev("devready", "manifest", "requirements.txt", 2)],
  PostgreSQL: [ev("devready", "readme", "README.md", 2)],
  SQLAlchemy: [ev("devready", "manifest", "requirements.txt", 2)],
  Docker: [ev("devready", "readme", "README.md", 2), ev("portfolio-site", "readme", "README.md", 45)],
  React: [ev("portfolio-site", "manifest", "package.json", 45)],
  TypeScript: [ev("portfolio-site", "language", null, 45)],
  OpenCV: [ev("lpr-opencv", "manifest", "requirements.txt", 190)],
  "scikit-learn": [ev("devready", "manifest", "requirements.txt", 2)],
};

const pick = (skills: string[]) =>
  Object.fromEntries(skills.filter((s) => EVIDENCE[s]).map((s) => [s, EVIDENCE[s]]));

/** match_score follows the backend formula with default weights. */
function job(
  n: number,
  title: string,
  company: string,
  location: string | null,
  is_remote: boolean,
  parts: { overlap: number; recency: number; tfidf: number; jaccard: number },
  matched: string[],
  missingReq: string[],
  missingPref: string[],
): MatchedJob {
  const score = 100 * (0.65 * parts.overlap + 0.2 * parts.recency + 0.15 * parts.tfidf);
  return {
    job_id: `mock-${n}`,
    title,
    company,
    location,
    is_remote,
    url: "https://www.arbeitnow.com/",
    source: "arbeitnow",
    source_url: null,
    match_score: Math.round(Math.min(100, score) * 100) / 100,
    overlap_score: parts.overlap,
    jaccard: parts.jaccard,
    recency_bonus: parts.recency,
    tfidf_similarity: parts.tfidf,
    matched_skills: matched,
    missing_required_skills: missingReq,
    missing_preferred_skills: missingPref,
    evidence: pick(matched),
  };
}

export const MOCK_MATCHES: MatchedJob[] = [
  job(1, "Backend Engineer (Python)", "Northwind Labs", "Berlin, Germany", true,
    { overlap: 0.9, recency: 1, tfidf: 0.34, jaccard: 0.8 },
    ["Python", "FastAPI", "PostgreSQL", "Docker"], [], ["Kubernetes"]),
  job(2, "Python Developer – Data Platform", "Helio Analytics", "Munich, Germany", false,
    { overlap: 0.71, recency: 1, tfidf: 0.29, jaccard: 0.6 },
    ["Python", "SQLAlchemy", "PostgreSQL"], ["AWS"], ["Airflow"]),
  job(3, "Software Engineer, APIs", "Kestrel Pay", "Remote (EU)", true,
    { overlap: 0.67, recency: 1, tfidf: 0.22, jaccard: 0.5 },
    ["Python", "FastAPI", "Docker"], ["Kubernetes"], ["Terraform"]),
  job(4, "Full-Stack Engineer", "Brightfold", "Hamburg, Germany", false,
    { overlap: 0.6, recency: 0.85, tfidf: 0.18, jaccard: 0.6 },
    ["Python", "React", "TypeScript"], ["AWS", "GraphQL"], []),
  job(5, "Backend Developer (Go/Python)", "Fernweh Mobility", "Remote", true,
    { overlap: 0.44, recency: 1, tfidf: 0.15, jaccard: 0.33 },
    ["Python", "PostgreSQL"], ["Go", "Kubernetes"], ["Kafka"]),
  job(6, "Machine Learning Engineer", "Lumen Vision", "Cologne, Germany", false,
    { overlap: 0.55, recency: 0.45, tfidf: 0.12, jaccard: 0.5 },
    ["Python", "scikit-learn", "OpenCV"], ["PyTorch", "AWS"], ["Kubernetes"]),
];

const DEMONSTRATED = Object.keys(EVIDENCE).concat(["Git", "Linux"]);

export function buildMockResult(
  scenario: MockScenario,
  request: AnalysisRequest,
  now = new Date(),
): AnalysisResult {
  const base = {
    meta: {
      cache_status: "cached" as const,
      profile_fetched_at: new Date(now.getTime() - 6 * 60_000).toISOString(),
      target_role: request.target_role,
      matcher_version: "lexical-v1 (mock)",
      jobs_excluded: 0,
    },
  };

  if (scenario === "insufficient") {
    return {
      ...base,
      meta: { ...base.meta, cache_status: "fresh", profile_fetched_at: now.toISOString() },
      readiness: {
        status: "insufficient_evidence",
        score: null,
        reason:
          "Found 1 public repository (dotfiles) with no README, no dependency manifest and no recognised language bytes.",
        threshold:
          "At least one repository with a README, a requirements.txt or package.json, or recognised source code.",
      },
      match: { username: request.username, demonstrated_skills: [], total_jobs_evaluated: 412, matches: [] },
    };
  }

  // Filters beyond the date window are what empty the result set.
  const hasNarrowingFilter = Object.keys(request.filters).some((k) => k !== "published_after");
  if (scenario === "no-matches" && hasNarrowingFilter) {
    return {
      ...base,
      meta: { ...base.meta, jobs_excluded: 412 },
      readiness: { status: "scored", score: 58 },
      match: {
        username: request.username,
        demonstrated_skills: DEMONSTRATED,
        total_jobs_evaluated: 0,
        matches: [],
      },
    };
  }

  return {
    ...base,
    meta: { ...base.meta, jobs_excluded: Object.keys(request.filters).length > 1 ? 183 : 0 },
    readiness: { status: "scored", score: 68 },
    match: {
      username: request.username,
      demonstrated_skills: DEMONSTRATED,
      total_jobs_evaluated: Object.keys(request.filters).length > 1 ? 229 : 412,
      matches: MOCK_MATCHES,
    },
  };
}
