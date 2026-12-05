import type { EvidenceItem, MatchResponse } from "@/types/api";

export interface SkillGap {
  skill: string;
  /** Titles of returned matches that require the skill and miss it. */
  requiredBy: string[];
  /** Titles of returned matches that prefer the skill and miss it. */
  preferredBy: string[];
  /** Number of matches considered. */
  outOf: number;
}

/**
 * Ranks missing skills by how often they block the returned matches.
 * Derived purely from MatchResponse, so it works with the real endpoint too.
 */
export function deriveSkillGaps(match: MatchResponse, limit = 6): SkillGap[] {
  const gaps = new Map<string, SkillGap>();
  const outOf = match.matches.length;
  const entry = (skill: string) => {
    let g = gaps.get(skill);
    if (!g) {
      g = { skill, requiredBy: [], preferredBy: [], outOf };
      gaps.set(skill, g);
    }
    return g;
  };
  for (const job of match.matches) {
    const label = `${job.title} · ${job.company}`;
    for (const s of new Set(job.missing_required_skills)) entry(s).requiredBy.push(label);
    for (const s of new Set(job.missing_preferred_skills)) entry(s).preferredBy.push(label);
  }
  return [...gaps.values()]
    .sort(
      (a, b) =>
        b.requiredBy.length - a.requiredBy.length ||
        b.preferredBy.length - a.preferredBy.length ||
        a.skill.localeCompare(b.skill),
    )
    .slice(0, limit);
}

export interface DemonstratedSkill {
  skill: string;
  /** Strongest evidence item per repository, strongest first. */
  evidence: EvidenceItem[];
  /**
   * Sum of each repository's best activity weight. A transparent stand-in
   * for "how much evidence": the API returns no proficiency value.
   */
  strength: number;
}

/**
 * Collects repository evidence per demonstrated skill from the matches'
 * evidence maps. The endpoint only returns evidence for skills that matched
 * a job, so other skills keep an empty list.
 */
export function deriveDemonstratedSkills(match: MatchResponse): DemonstratedSkill[] {
  const byRepo = new Map<string, Map<string, EvidenceItem>>();
  for (const job of match.matches) {
    for (const [skill, items] of Object.entries(job.evidence)) {
      const repos = byRepo.get(skill) ?? new Map<string, EvidenceItem>();
      for (const item of items) {
        const prev = repos.get(item.repo_name);
        if (!prev || item.activity_weight > prev.activity_weight) repos.set(item.repo_name, item);
      }
      byRepo.set(skill, repos);
    }
  }
  return match.demonstrated_skills
    .map((skill) => {
      const evidence = [...(byRepo.get(skill)?.values() ?? [])].sort(
        (a, b) => b.activity_weight - a.activity_weight || a.repo_name.localeCompare(b.repo_name),
      );
      const strength = Math.round(evidence.reduce((s, e) => s + e.activity_weight, 0) * 100) / 100;
      return { skill, evidence, strength };
    })
    .sort((a, b) => b.strength - a.strength || a.skill.localeCompare(b.skill));
}

export interface ScoreContext {
  n: number;
  avgOverlap: number;
  /** Matches with no missing required skill. */
  fullyCovered: number;
  topGap: string | null;
}

/** Facts derived from the returned matches, shown beside the market-fit ring. */
export function deriveScoreContext(match: MatchResponse): ScoreContext {
  const n = match.matches.length;
  const avgOverlap = n ? match.matches.reduce((s, j) => s + j.overlap_score, 0) / n : 0;
  const fullyCovered = match.matches.filter((j) => j.missing_required_skills.length === 0).length;
  return { n, avgOverlap, fullyCovered, topGap: deriveSkillGaps(match, 1)[0]?.skill ?? null };
}
