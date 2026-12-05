import type { ReactNode } from "react";
import { HoverTip } from "@/components/interaction";
import { formatDateTime, formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { AnalysisMeta, CacheStatus } from "@/types/analysis";
import { Gutter } from "@/components/common/Gutter";

const CACHE: Record<CacheStatus, { tone: string; hint: string }> = {
  fresh: { tone: "text-signal", hint: "Fetched from GitHub for this analysis." },
  cached: {
    tone: "text-signal",
    hint: "Reused a GitHub snapshot from the last 15 minutes instead of calling GitHub again.",
  },
  stale: {
    tone: "text-warn",
    hint: "GitHub was unavailable or rate-limited, so an older snapshot was used. Recent work may be missing.",
  },
};

function Fact({ k, v, hint, tone }: { k: string; v: ReactNode; hint: ReactNode; tone?: string }) {
  return (
    <HoverTip content={hint}>
      <div className="rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" tabIndex={0}>
        <div className="text-subtle">{k}</div>
        <div className={cn("text-foreground", tone)}>{v}</div>
      </div>
    </HoverTip>
  );
}

/** Run facts in the 68px gutter, each explained on hover or focus. */
export function ResultsGutter({ meta }: { meta: AnalysisMeta }) {
  const cache = CACHE[meta.cache_status];
  return (
    <Gutter className="lg:gap-3">
      <Fact hint={cache.hint} k="snap" tone={cache.tone} v={meta.cache_status} />
      <Fact
        hint={`GitHub data fetched ${formatDateTime(meta.profile_fetched_at)}.`}
        k="fetched"
        v={
          <time className="tabular-nums" dateTime={meta.profile_fetched_at}>
            {formatRelative(meta.profile_fetched_at).replace(/ ago$/, "")}
          </time>
        }
      />
      <Fact
        hint="Matching algorithm version. Scores from different versions aren't directly comparable."
        k="matcher"
        v={meta.matcher_version}
      />
    </Gutter>
  );
}
