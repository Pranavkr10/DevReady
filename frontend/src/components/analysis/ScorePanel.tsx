import { motion } from "framer-motion";
import { useState } from "react";
import { PinnedPopover, REVEAL, useReveal } from "@/components/interaction";
import { useCountUp } from "@/hooks/useCountUp";
import { deriveScoreContext } from "@/lib/insights";
import type { MatchResponse } from "@/types/api";

function band(score: number) {
  if (score >= 75) return "strong fit";
  if (score >= 50) return "developing fit";
  return "early fit";
}

function Row({ k, v, tone }: { k: string; v: string; tone?: string }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-muted-foreground">{k}</dt>
      <dd className={tone ?? "tabular-nums text-foreground"}>{v}</dd>
    </div>
  );
}

/**
 * Sticky score anchor: the number, a hairline bar that draws in, and the
 * match-derived context that explains it. The score itself is proposed.
 */
export function ScorePanel({
  score,
  match,
  jobsExcluded,
}: {
  score: number;
  match: MatchResponse;
  jobsExcluded: number;
}) {
  const { reduced, delay } = useReveal();
  const [open, setOpen] = useState(false);
  const shown = useCountUp(score, reduced ? 0 : REVEAL.ringDuration * 1000);
  const ctx = deriveScoreContext(match);
  const overlap = Math.round(ctx.avgOverlap * 100);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <span className="label-mono">market-fit score</span>
        <span className="font-mono text-mono-sm text-warn">proposed</span>
      </div>

      <PinnedPopover
        label="market fit"
        onOpenChange={setOpen}
        trigger={
          <button
            aria-label={`Market fit ${Math.round(score)} out of 100, ${band(score)}. Show context.`}
            className="-m-1 block w-[calc(100%+0.5rem)] rounded-sm p-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            type="button"
          >
            <motion.span
              animate={{ opacity: open ? 0.85 : 1 }}
              className="flex flex-col gap-3"
              transition={{ duration: 0.18 }}
            >
              <span className="flex items-baseline gap-2">
                <span className="font-display text-display-lg tabular-nums">{Math.round(shown)}</span>
                <span className="font-mono text-mono-md text-muted-foreground">/ 100</span>
                <span className="ml-auto font-mono text-mono-sm text-signal">{band(score)}</span>
              </span>
              <span aria-hidden className="block h-1.5 w-full overflow-hidden bg-track">
                <motion.span
                  animate={{ scaleX: 1 }}
                  className="block h-full origin-left bg-primary"
                  initial={reduced ? false : { scaleX: 0 }}
                  style={{ width: `${score}%` }}
                  transition={{
                    duration: reduced ? 0 : REVEAL.ringDuration,
                    ease: [0.22, 1, 0.36, 1],
                    delay: delay("score"),
                  }}
                />
              </span>
            </motion.span>
          </button>
        }
      >
        <div className="space-y-2.5">
          <p className="leading-relaxed text-muted-foreground">
            Proposed metric. The backend doesn&apos;t compute a market-fit score yet, so this number is mock data.
            Everything listed under it is derived from the returned matches and works with the real API.
          </p>
          <dl className="space-y-1 font-mono text-[11px]">
            <Row k="jobs evaluated" v={match.total_jobs_evaluated.toLocaleString()} />
            <Row k="excluded by filters" v={jobsExcluded.toLocaleString()} />
            <Row k="matches returned" v={String(ctx.n)} />
          </dl>
        </div>
      </PinnedPopover>

      {ctx.n > 0 && (
        <p className="text-body-sm text-muted-foreground">
          Your repositories cover {overlap}% of the skills your {ctx.n} matches list, on average.{" "}
          {ctx.topGap ? `${ctx.topGap} is the most common gap.` : "No skill gaps across these matches."}
        </p>
      )}

      <div className="border-t border-hairline pt-3 font-mono text-mono-sm">
        <p className="mb-1.5 text-muted-foreground">ACROSS {ctx.n} MATCHES</p>
        <dl className="flex flex-col gap-1">
          <Row k="avg skill overlap" v={`${overlap}%`} />
          <Row k="all required skills" v={`${ctx.fullyCovered}/${ctx.n} jobs`} />
          <Row k="top gap" tone="text-warn" v={ctx.topGap ?? "none"} />
        </dl>
      </div>
    </div>
  );
}
