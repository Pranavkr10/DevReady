import { ArrowUpRight } from "lucide-react";
import { ExpandableRow } from "@/components/interaction";
import { Badge } from "@/components/ui/badge";
import { shortAge, skipReason } from "@/lib/activity";
import { cn } from "@/lib/utils";
import type { ProfileRepo } from "@/types/profile";

function activityText(r: ProfileRepo): { text: string; tone: string } {
  if (!r.analysis) return { text: "not analyzed", tone: "text-subtle" };
  const { activity_status: s, days_since_push: d } = r.analysis;
  if (s === "unknown" || d === null) return { text: "push date unknown", tone: "text-muted-foreground" };
  return { text: `${s} ${shortAge(d)}`, tone: s === "active" ? "text-signal" : "text-muted-foreground" };
}

const SKIP_TEXT: Record<string, string> = {
  fork: "Forks aren't analyzed: the code is mostly someone else's work.",
  archived: "Archived repositories aren't analyzed.",
  empty: "Empty repositories aren't analyzed: there's no code to read.",
};

export function RepoLedger({ repos }: { repos: ProfileRepo[] }) {
  return (
    <ol aria-label="Repositories" className="divide-y divide-hairline">
      {repos.map((r, i) => {
        const skipped = skipReason(r);
        const activity = activityText(r);
        return (
          <li className="flex" key={r.name}>
            <div className="sunken w-[68px] shrink-0 border-r border-hairline px-3 py-3 font-mono text-mono-sm tabular-nums text-subtle">
              {String(i + 1).padStart(2, "0")}
            </div>
            <ExpandableRow
              className="min-w-0 flex-1"
              header={
                <span className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3 pl-4 pr-1 font-mono">
                  <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                    <span className={cn("text-mono-md", skipped ? "text-muted-foreground" : "text-foreground")}>{r.name}</span>
                    {r.language && <span className="text-mono-sm text-signal">{r.language}</span>}
                    {skipped && <Badge variant="neutral">{skipped}</Badge>}
                  </span>
                  <span className="flex items-center gap-4 text-mono-sm tabular-nums text-muted-foreground">
                    <span>
                      {r.stargazers_count.toLocaleString()} ★<span className="sr-only"> stars</span>
                    </span>
                    <span className={activity.tone}>{activity.text}</span>
                  </span>
                </span>
              }
              headerIsToggle
              toggleLabel={`Details for ${r.name}`}
              variant="ledger"
            >
              <div className="sunken flex flex-col gap-2.5 border-t border-hairline px-4 py-3">
                <p className="text-body-sm text-muted-foreground">{r.description ?? "No description on GitHub."}</p>
                {skipped ? (
                  <p className="font-mono text-mono-sm text-subtle">{SKIP_TEXT[skipped]}</p>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="mr-1 font-mono text-mono-sm text-muted-foreground">skills detected:</span>
                      {r.analysis!.detected_skills.length === 0 ? (
                        <span className="font-mono text-mono-sm text-warn">none</span>
                      ) : (
                        r.analysis!.detected_skills.map((s) => (
                          <Badge key={s} variant="match">
                            {s}
                          </Badge>
                        ))
                      )}
                    </div>
                    <p className="font-mono text-mono-sm text-muted-foreground">
                      evidence weight {r.analysis!.activity_weight.toFixed(2)} · {r.analysis!.open_issue_count} open issue
                      {r.analysis!.open_issue_count === 1 ? "" : "s"} · {r.forks_count} fork{r.forks_count === 1 ? "" : "s"}
                      {r.topics.length > 0 && ` · topics: ${r.topics.join(", ")}`}
                    </p>
                  </>
                )}
                <a
                  className="inline-flex w-fit items-center gap-1 rounded-sm font-mono text-mono-sm text-signal underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  href={r.html_url}
                  rel="noopener noreferrer"
                  target="_blank"
                >
                  open on GitHub
                  <ArrowUpRight aria-hidden className="size-3" />
                  <span className="sr-only">(opens in a new tab)</span>
                </a>
              </div>
            </ExpandableRow>
          </li>
        );
      })}
    </ol>
  );
}
