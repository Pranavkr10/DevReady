/**
 * MOCK DATA — not a real API. A GitHub profile for the Profile tab until the
 * backend exposes one. Repositories and skills match the mock analysis
 * evidence, so all tabs describe the same developer.
 */
import { activityFor } from "@/lib/activity";
import type { ProfileOverview, ProfileRepo } from "@/types/profile";

export type ProfileScenario = "profile" | "stale" | "no-repos" | "not-found" | "error";

export const PROFILE_SCENARIOS: { value: ProfileScenario; label: string }[] = [
  { value: "profile", label: "Profile" },
  { value: "stale", label: "Stale, partial snapshot" },
  { value: "no-repos", label: "No public repos" },
  { value: "not-found", label: "User not found" },
  { value: "error", label: "Request fails" },
];

let currentScenario: ProfileScenario = "profile";
export const getProfileScenario = (): ProfileScenario => currentScenario;
export const setProfileScenario = (s: ProfileScenario): void => {
  currentScenario = s;
};

const DAY = 86_400_000;

interface Seed {
  name: string;
  description: string | null;
  language: string | null;
  topics?: string[];
  stars: number;
  forks?: number;
  size?: number;
  fork?: boolean;
  archived?: boolean;
  pushedDaysAgo: number | null;
  languages?: Record<string, number>;
  skills?: string[];
  issues?: number;
}

const SEEDS: Seed[] = [
  { name: "devready", description: "Turns public GitHub evidence into job-market readiness, with the evidence behind every number.", language: "Python", topics: ["fastapi", "postgresql", "career"], stars: 41, forks: 3, pushedDaysAgo: 2, languages: { Python: 182_400, TypeScript: 96_300, Dockerfile: 1_200 }, skills: ["Python", "FastAPI", "PostgreSQL", "SQLAlchemy", "Docker", "scikit-learn"], issues: 4 },
  { name: "portfolio-site", description: "Personal site built with React and TypeScript.", language: "TypeScript", topics: ["react"], stars: 6, pushedDaysAgo: 45, languages: { TypeScript: 64_100, CSS: 12_800, HTML: 2_300 }, skills: ["React", "TypeScript", "Docker"], issues: 0 },
  { name: "lpr-opencv", description: "Licence-plate recognition experiments with OpenCV.", language: "Python", topics: ["computer-vision"], stars: 12, forks: 2, pushedDaysAgo: 190, languages: { Python: 48_900, "Jupyter Notebook": 210_000 }, skills: ["Python", "OpenCV"], issues: 1 },
  { name: "scraper-kit", description: null, language: "Python", stars: 2, pushedDaysAgo: 410, languages: { Python: 21_700 }, skills: ["Python"], issues: 0 },
  { name: "dotfiles", description: "Shell and editor config.", language: "Shell", stars: 0, pushedDaysAgo: 700, languages: { Shell: 4_100, Lua: 2_600 }, skills: [], issues: 0 },
  { name: "fastapi", description: "FastAPI framework, high performance, easy to learn.", language: "Python", stars: 0, fork: true, pushedDaysAgo: 300 },
  { name: "old-blog", description: "Jekyll blog, no longer maintained.", language: "HTML", stars: 1, archived: true, pushedDaysAgo: 1400 },
  { name: "scratch", description: null, language: null, stars: 0, size: 0, pushedDaysAgo: null },
];

/** Ages are relative to the snapshot time, as in the analyzer. */
function repo(s: Seed, fetched: Date): ProfileRepo {
  const pushed_at = s.pushedDaysAgo === null ? null : new Date(fetched.getTime() - s.pushedDaysAgo * DAY).toISOString();
  const eligible = !s.fork && !s.archived && (s.size ?? 1) > 0;
  return {
    name: s.name,
    html_url: `https://github.com/octocat/${s.name}`,
    description: s.description,
    language: s.language,
    topics: s.topics ?? [],
    stargazers_count: s.stars,
    forks_count: s.forks ?? 0,
    size: s.size ?? 512,
    is_fork: s.fork ?? false,
    is_archived: s.archived ?? false,
    pushed_at,
    analysis: eligible
      ? {
          days_since_push: s.pushedDaysAgo,
          ...activityFor(s.pushedDaysAgo),
          languages: s.languages ?? {},
          detected_skills: s.skills ?? [],
          open_issue_count: s.issues ?? 0,
        }
      : null,
  };
}

export function buildMockProfile(username: string, scenario: ProfileScenario, refresh: boolean, now = new Date()): ProfileOverview {
  const stale = scenario === "stale" && !refresh;
  const fetched = new Date(now.getTime() - (refresh ? 0 : stale ? 26 * 3600_000 : 4 * 60_000));
  const repos = scenario === "no-repos" ? [] : SEEDS.map((s) => repo(s, fetched));
  const analyzed = repos.filter((r) => r.analysis);
  const language_distribution: Record<string, number> = {};
  for (const r of analyzed)
    for (const [lang, bytes] of Object.entries(r.analysis!.languages))
      language_distribution[lang] = (language_distribution[lang] ?? 0) + bytes;
  const recency = analyzed.map((r) => r.analysis!.days_since_push).filter((d): d is number => d !== null);

  return {
    user: {
      login: username,
      name: scenario === "no-repos" ? null : "Mona Octocat",
      avatar_url: null,
      html_url: `https://github.com/${username}`,
      bio: scenario === "no-repos" ? null : "Backend & data. Python, PostgreSQL, a little computer vision.",
      company: scenario === "no-repos" ? null : "@northwind-labs",
      location: scenario === "no-repos" ? null : "Berlin, Germany",
      public_repos: repos.length,
      followers: 87,
      following: 12,
      created_at: new Date(now.getTime() - 6 * 365 * DAY).toISOString(),
    },
    fetched_at: fetched.toISOString(),
    cache_status: refresh ? "fresh" : stale ? "stale" : "cached",
    is_partial: stale,
    attempted_repo_count: analyzed.length,
    language_distribution,
    commit_recency_days: recency.length ? Math.min(...recency) : null,
    repos,
  };
}
