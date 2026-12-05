import type { MatchedJob } from "@/types/api";

/**
 * Evidence trace between the skill lists and the job list: hovering (or
 * focusing) one side dims what the other side doesn't share with it.
 */
export type Trace = { kind: "job"; jobId: string; skills: Set<string> } | { kind: "skill"; skill: string } | null;

/** Every skill a job lists: what you have and what it misses. */
export function jobSkills(job: MatchedJob): Set<string> {
  return new Set([...job.matched_skills, ...job.missing_required_skills, ...job.missing_preferred_skills]);
}

export const traceJob = (job: MatchedJob): Trace => ({ kind: "job", jobId: job.job_id, skills: jobSkills(job) });

/** For skill rows while a job is traced: is this skill listed by it? null = no job traced. */
export function skillInTrace(trace: Trace, skill: string): boolean | null {
  return trace?.kind === "job" ? trace.skills.has(skill) : null;
}

/** For job rows while a skill is traced: does this job list it? null = no skill traced. */
export function jobInTrace(trace: Trace, job: MatchedJob): boolean | null {
  return trace?.kind === "skill" ? jobSkills(job).has(trace.skill) : null;
}

export function traceLabel(trace: Trace): string {
  if (!trace) return "hover a job or skill to trace evidence";
  return trace.kind === "job"
    ? `tracing: ${[...trace.skills].join(" · ") || "no listed skills"}`
    : `jobs listing ${trace.skill}`;
}
