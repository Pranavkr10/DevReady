import { motion } from "framer-motion";
import { HoverTip, useReveal } from "@/components/interaction";
import type { SkillGap } from "@/lib/insights";
import { spring } from "@/lib/motion";
import { skillInTrace, type Trace } from "@/lib/trace";
import { cn } from "@/lib/utils";
import { SectionHead } from "./SectionHead";
import { traceClass } from "./traceStyle";

function JobList({ title, jobs }: { title: string; jobs: string[] }) {
  if (jobs.length === 0) return null;
  return (
    <div>
      <p className="label-mono mb-0.5">{title}</p>
      <ul className="space-y-0.5">
        {jobs.map((j) => (
          <li key={j}>{j}</li>
        ))}
      </ul>
    </div>
  );
}

export function SkillGaps({ gaps, trace, onTrace }: { gaps: SkillGap[]; trace: Trace; onTrace: (t: Trace) => void }) {
  const { reduced, delay } = useReveal();
  return (
    <section aria-label="Top skill gaps" className="flex flex-col gap-3 p-4">
      <SectionHead
        aside="0 repo evidence"
        info="Skills your matched jobs list that no repository shows, ranked by how many jobs require them, then prefer them. The bar is solid for required, faded for preferred."
        title="Top skill gaps · job frequency"
        tone="warn"
      />
      {gaps.length === 0 ? (
        <p className="border-l border-hairline pl-5 text-body-sm text-muted-foreground">
          No gaps: your evidence covers every skill these jobs list.
        </p>
      ) : (
        <ul className="flex flex-col gap-0.5 border-l border-hairline pl-3">
          {gaps.map((g, i) => {
            const req = g.requiredBy.length;
            const pref = g.preferredBy.length;
            const enter = () => onTrace({ kind: "skill", skill: g.skill });
            return (
              <li key={g.skill}>
                <HoverTip
                  content={
                    <div className="space-y-2">
                      <p>
                        <span className="font-medium">{g.skill}</span> isn&apos;t in any repository.
                      </p>
                      <JobList jobs={g.requiredBy} title={`required by ${req}`} />
                      <JobList jobs={g.preferredBy} title={`preferred by ${pref}`} />
                    </div>
                  }
                >
                  <div
                    aria-label={`${g.skill}: required by ${req}, preferred by ${pref} of ${g.outOf} matched jobs`}
                    className={cn(
                      "flex items-center justify-between gap-3 rounded-sm px-2 py-1 transition-[opacity,background-color] duration-150 hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                      traceClass(skillInTrace(trace, g.skill)),
                    )}
                    onBlur={() => onTrace(null)}
                    onFocus={enter}
                    onMouseEnter={enter}
                    onMouseLeave={() => onTrace(null)}
                    tabIndex={0}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <span aria-hidden className="size-2 shrink-0 rounded-full bg-warn" />
                      <span className="font-mono text-mono-md">{g.skill}</span>
                      <span className="truncate font-mono text-mono-sm tabular-nums text-warn">
                        {req + pref}/{g.outOf} matches · {req} required
                      </span>
                    </span>
                    <span className="h-1.5 w-28 shrink-0 overflow-hidden bg-track">
                      <motion.span
                        className="flex h-full origin-left"
                        initial={reduced ? false : { scaleX: 0 }}
                        transition={{ ...spring.soft, delay: delay("skills", i) }}
                        viewport={{ once: true }}
                        whileInView={{ scaleX: 1 }}
                      >
                        <span className="bg-warn" style={{ width: `${(req / g.outOf) * 100}%` }} />
                        <span className="bg-warn/40" style={{ width: `${(pref / g.outOf) * 100}%` }} />
                      </motion.span>
                    </span>
                  </div>
                </HoverTip>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
