import { createContext, useContext } from "react";

/**
 * Results timeline (seconds). Score ring draws first, skill bars grow with
 * a 60ms stagger, then job rows enter with a 40ms stagger. With ~10 skills
 * and ~6 jobs the whole reveal settles in about 1.5s (budget: 1.8s).
 */
export const REVEAL = {
  score: 0,
  skills: 0.35,
  jobs: 0.7,
  ringDuration: 1.1,
  stagger: { score: 0, skills: 0.06, jobs: 0.04 },
} as const;

export type RevealPhase = "score" | "skills" | "jobs";

export const RevealContext = createContext({ reduced: false });

export function useReveal() {
  const { reduced } = useContext(RevealContext);
  return {
    reduced,
    delay: (phase: RevealPhase, index = 0) =>
      reduced ? 0 : REVEAL[phase] + index * REVEAL.stagger[phase],
  };
}

