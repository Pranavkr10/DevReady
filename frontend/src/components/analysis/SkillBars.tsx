import { motion } from "framer-motion";
import { useState } from "react";
import { DetailDrawer, HoverTip, useReveal } from "@/components/interaction";
import type { DemonstratedSkill } from "@/lib/insights";
import { spring } from "@/lib/motion";
import { skillInTrace, type Trace } from "@/lib/trace";
import { cn } from "@/lib/utils";
import { EvidenceList } from "./EvidenceList";
import { sourceLabel } from "./evidence";
import { SectionHead } from "./SectionHead";
import { traceClass } from "./traceStyle";

const STRENGTH_EXPLAINER =
  "Evidence strength adds each repository's activity weight for the skill: 1.00 if pushed in the last 30 days, 0.85 within 90, 0.45 within a year, 0.20 older. The API returns no proficiency value, so this measures evidence, not skill level.";

function SkillTip({ s }: { s: DemonstratedSkill }) {
  return (
    <div className="space-y-1.5">
      <p>
        <span className="font-medium">{s.skill}</span>
        <span className="ml-2 font-mono text-subtle">
          strength {s.strength.toFixed(2)} · {s.evidence.length} repo{s.evidence.length === 1 ? "" : "s"}
        </span>
      </p>
      <ul className="space-y-0.5 font-mono text-[11px]">
        {s.evidence.map((e) => (
          <li className="flex justify-between gap-4" key={e.repo_name}>
            <span>{e.repo_name}</span>
            <span className="text-subtle">{sourceLabel(e)}</span>
          </li>
        ))}
      </ul>
      <p className="font-mono text-[10px] text-subtle">click to inspect</p>
    </div>
  );
}

export function SkillBars({
  skills,
  trace,
  onTrace,
}: {
  skills: DemonstratedSkill[];
  trace: Trace;
  onTrace: (t: Trace) => void;
}) {
  const { reduced, delay } = useReveal();
  const [inspect, setInspect] = useState<DemonstratedSkill | null>(null);
  const max = Math.max(1, ...skills.map((s) => s.strength));

  return (
    <section aria-label="Demonstrated skills" className="flex flex-col gap-3 p-4">
      <SectionHead aside="hover to trace" info={STRENGTH_EXPLAINER} title="Demonstrated skills · repo evidence" />
      <ul className="flex flex-col gap-0.5 border-l border-hairline pl-3">
        {skills.map((s, i) => {
          const has = s.evidence.length > 0;
          const repos = s.evidence.length;
          return (
            <li key={s.skill}>
              <HoverTip content={has ? <SkillTip s={s} /> : "No repository evidence found"} tone={has ? "default" : "warn"}>
                <button
                  aria-label={`${s.skill}: ${has ? `evidence strength ${s.strength.toFixed(2)} from ${repos} repositories` : "no repository evidence found"}. Inspect evidence.`}
                  className={cn(
                    "group flex w-full items-center justify-between gap-3 rounded-sm px-2 py-1 text-left transition-[opacity,background-color] duration-150 hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                    traceClass(skillInTrace(trace, s.skill)),
                  )}
                  onBlur={() => onTrace(null)}
                  onClick={() => setInspect(s)}
                  onFocus={() => onTrace({ kind: "skill", skill: s.skill })}
                  onMouseEnter={() => onTrace({ kind: "skill", skill: s.skill })}
                  onMouseLeave={() => onTrace(null)}
                  type="button"
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <span aria-hidden className={cn("size-2 shrink-0 rounded-full", has ? "bg-primary" : "border border-warn")} />
                    <span className="font-mono text-mono-md">{s.skill}</span>
                    <span className={cn("truncate font-mono text-mono-sm", has ? "text-muted-foreground" : "text-warn")}>
                      {has ? `${repos} repo${repos === 1 ? "" : "s"} · strength ${s.strength.toFixed(2)}` : "no repository evidence"}
                    </span>
                  </span>
                  <span className="h-1.5 w-28 shrink-0 overflow-hidden bg-track">
                    {has && (
                      <motion.span
                        className="block h-full origin-left bg-primary"
                        initial={reduced ? false : { scaleX: 0 }}
                        style={{ width: `${(s.strength / max) * 100}%` }}
                        transition={{ ...spring.soft, delay: delay("skills", i) }}
                        viewport={{ once: true }}
                        whileInView={{ scaleX: 1 }}
                      />
                    )}
                  </span>
                </button>
              </HoverTip>
            </li>
          );
        })}
      </ul>

      <DetailDrawer
        description={
          inspect && inspect.evidence.length > 0
            ? `strength ${inspect.strength.toFixed(2)} · ${inspect.evidence.length} repositories`
            : undefined
        }
        emptyText="This skill was detected in your profile, but it didn't match any of the returned jobs, so the API didn't include its evidence."
        emptyTitle="No repository evidence returned"
        onOpenChange={(o) => !o && setInspect(null)}
        open={inspect !== null}
        status={inspect && inspect.evidence.length === 0 ? "empty" : "ready"}
        title={inspect?.skill ?? ""}
      >
        {inspect && (
          <div className="space-y-4">
            <EvidenceList items={inspect.evidence} />
            <p className="text-xs leading-relaxed text-muted-foreground">{STRENGTH_EXPLAINER}</p>
          </div>
        )}
      </DetailDrawer>
    </section>
  );
}
