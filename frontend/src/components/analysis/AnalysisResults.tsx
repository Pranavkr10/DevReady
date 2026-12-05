import { useMemo, useState } from "react";
import { ResultReveal, RevealSection } from "@/components/interaction";
import { deriveDemonstratedSkills, deriveSkillGaps } from "@/lib/insights";
import type { Trace } from "@/lib/trace";
import type { AnalysisResult } from "@/types/analysis";
import { InsufficientEvidence } from "./AnalysisStates";
import { JobMatches, type RelaxAction } from "./JobMatches";
import { ResultsGutter } from "./ResultsGutter";
import { ScorePanel } from "./ScorePanel";
import { SkillBars } from "./SkillBars";
import { SkillGaps } from "./SkillGaps";

/**
 * Gutter · sticky score anchor · evidence column. Revealed score → skills →
 * jobs; hovering a skill or job traces it across the other list.
 */
export function AnalysisResults({ result, relax }: { result: AnalysisResult; relax: RelaxAction | null }) {
  const { meta, readiness, match } = result;
  const gaps = useMemo(() => deriveSkillGaps(match), [match]);
  const skills = useMemo(() => deriveDemonstratedSkills(match), [match]);
  const [trace, setTrace] = useState<Trace>(null);

  return (
    <ResultReveal>
      <section aria-label={`Results for @${match.username}`}>
        {readiness.status === "insufficient_evidence" ? (
          <RevealSection phase="score">
            <InsufficientEvidence reason={readiness.reason} threshold={readiness.threshold} />
          </RevealSection>
        ) : (
          <div className="flex flex-col lg:flex-row">
            <ResultsGutter meta={meta} />
            <div className="w-full shrink-0 border-b border-hairline p-4 lg:sticky lg:top-[52px] lg:w-[300px] lg:self-start lg:border-b-0 lg:border-r">
              <RevealSection phase="score">
                <ScorePanel jobsExcluded={meta.jobs_excluded} match={match} score={readiness.score} />
              </RevealSection>
            </div>
            <div className="flex min-w-0 flex-1 flex-col divide-y divide-hairline">
              <RevealSection phase="skills">
                <SkillBars onTrace={setTrace} skills={skills} trace={trace} />
              </RevealSection>
              <RevealSection phase="skills">
                <SkillGaps gaps={gaps} onTrace={setTrace} trace={trace} />
              </RevealSection>
              <JobMatches matches={match.matches} onTrace={setTrace} relax={relax} trace={trace} />
            </div>
          </div>
        )}
      </section>
    </ResultReveal>
  );
}
