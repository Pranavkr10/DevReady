import { HoverTip } from "@/components/interaction";
import { scoreComponents } from "@/lib/scoring";
import { cn } from "@/lib/utils";
import type { MatchedJob } from "@/types/api";

/** One accent, three strengths: the parts stay distinguishable without new hues. */
const SHADE: Record<string, string> = {
  overlap: "bg-primary",
  recency: "bg-primary/55",
  tfidf: "bg-primary/25",
};

/** In-place score explanation (accordion layer). Never put this in a drawer. */
export function ScoreBreakdown({ job }: { job: MatchedJob }) {
  const parts = scoreComponents(job);
  return (
    <div className="space-y-3">
      <div aria-hidden className="flex h-1.5 overflow-hidden rounded-full bg-surface-2">
        {parts.map((p) => (
          <div className={SHADE[p.key]} key={p.key} style={{ width: `${p.points}%` }} />
        ))}
      </div>
      <table className="w-full font-mono text-[11px] tabular-nums">
        <caption className="sr-only">Score components for {job.title}</caption>
        <thead className="text-subtle">
          <tr>
            <th className="pb-1 text-left font-normal">component</th>
            <th className="pb-1 text-right font-normal">value</th>
            <th className="pb-1 text-right font-normal">weight</th>
            <th className="pb-1 text-right font-normal">points</th>
          </tr>
        </thead>
        <tbody>
          {parts.map((p) => (
            <tr key={p.key}>
              <td className="py-0.5">
                <HoverTip content={p.explain}>
                  <span className="inline-flex cursor-help items-center gap-1.5 font-sans text-xs underline decoration-hairline-strong decoration-dotted underline-offset-4">
                    <span aria-hidden className={cn("size-1.5 rounded-sm", SHADE[p.key])} />
                    {p.label}
                  </span>
                </HoverTip>
              </td>
              <td className="text-right">{p.value.toFixed(2)}</td>
              <td className="text-right text-subtle">×{p.weight.toFixed(2)}</td>
              <td className="text-right">{p.points.toFixed(1)}</td>
            </tr>
          ))}
          <tr className="border-t border-hairline">
            <td className="pt-1 font-sans text-xs font-medium">Match score</td>
            <td />
            <td />
            <td className="pt-1 text-right font-medium">{job.match_score.toFixed(1)}</td>
          </tr>
        </tbody>
      </table>
      <p className="font-mono text-[10px] text-subtle">
        jaccard {job.jaccard.toFixed(2)} — reference only, not used for ranking
      </p>
    </div>
  );
}
