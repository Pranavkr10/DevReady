import { ArrowUpRight, History as HistoryIcon, Play } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { MockScenarioPicker } from "@/components/common/MockScenarioPicker";
import { ExpandableRow, ExpandableRowSkeleton, SkeletonSwap, StateBlock } from "@/components/interaction";
import { TopbarActions } from "@/components/layout/TopbarActions";
import { Button } from "@/components/ui/button";
import { useRunHistory } from "@/hooks/useRunHistory";
import { isMockMode } from "@/lib/env";
import { formatDateTime } from "@/lib/format";
import { formatRunTime, runFilters, runLabel, scoreDelta, type ScoreDelta } from "@/lib/history";
import { cn } from "@/lib/utils";
import { getHistoryScenario, HISTORY_SCENARIOS, setHistoryScenario } from "@/mocks/history";
import type { AnalysisRunSummary, RerunState } from "@/types/history";

/** Shared column layout for the header and every row. */
const COLS = "grid grid-cols-2 gap-x-3 gap-y-0.5 sm:grid-cols-12";

type Outcome = "scored" | "insufficient" | "failed" | "running";

function outcomeOf(run: AnalysisRunSummary): Outcome {
  if (run.status === "failed") return "failed";
  if (run.status !== "complete") return "running";
  return run.readiness?.status === "scored" ? "scored" : "insufficient";
}

const STATUS: Record<Outcome, { text: string; tone: string }> = {
  scored: { text: "complete", tone: "text-signal" },
  insufficient: { text: "no score", tone: "text-warn" },
  failed: { text: "failed", tone: "text-warn" },
  running: { text: "running", tone: "text-muted-foreground" },
};

function Delta({ d }: { d: ScoreDelta }) {
  if (d.delta === 0) return <span className="text-muted-foreground">±0</span>;
  return (
    <span className={d.delta > 0 ? "text-signal" : "text-warn"}>
      {d.delta > 0 ? "+" : "−"}
      {Math.abs(d.delta)}
    </span>
  );
}

function RunHeader({ run, delta }: { run: AnalysisRunSummary; delta: ScoreDelta | null }) {
  const outcome = outcomeOf(run);
  const status = STATUS[outcome];
  const score = run.readiness?.status === "scored" ? run.readiness.score : null;
  return (
    <span className={cn(COLS, "items-center py-3 pl-4 pr-1 font-mono text-mono-sm")}>
      <span className="tabular-nums text-foreground sm:col-span-3">
        {runLabel(run)} ·{" "}
        <time dateTime={run.created_at} title={formatDateTime(run.created_at)}>
          {formatRunTime(run.created_at)}
        </time>
      </span>
      <span className="col-start-1 row-start-2 truncate text-muted-foreground sm:col-span-4 sm:col-start-auto sm:row-start-auto">
        {run.request.target_role.toLowerCase()} <span className="text-subtle">· @{run.request.username}</span>
      </span>
      <span className="text-right tabular-nums sm:col-span-2">
        {score === null ? (
          <span className="text-subtle">—</span>
        ) : (
          <>
            <span className="text-mono-md text-foreground">{Math.round(score)}</span>
            {delta && (
              <span className="ml-1.5">
                <Delta d={delta} />
              </span>
            )}
          </>
        )}
      </span>
      <span className={cn("text-right sm:col-span-3", status.tone)}>
        {outcome === "running" && <span aria-hidden className="animate-pulse-ring mr-1.5 inline-block size-1.5 rounded-full bg-primary" />}
        {status.text}
      </span>
    </span>
  );
}

function RunDetail({ run, delta }: { run: AnalysisRunSummary; delta: ScoreDelta | null }) {
  const navigate = useNavigate();
  const rerun = () =>
    navigate("/analyze", { state: { rerun: { request: run.request, madeAt: run.created_at } } satisfies RerunState });
  const outcome = outcomeOf(run);

  return (
    <div className="sunken flex flex-col gap-2 border-t border-hairline px-4 py-3 font-mono text-mono-sm">
      {outcome === "failed" && <p className="text-warn">└ error: {run.error ?? "the run failed without a message"}</p>}

      {outcome === "insufficient" && run.readiness?.status === "insufficient_evidence" && (
        <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[5rem_1fr]">
          <dt className="text-muted-foreground">found</dt>
          <dd>{run.readiness.reason}</dd>
          <dt className="text-muted-foreground">needed</dt>
          <dd className="text-warn">{run.readiness.threshold}</dd>
        </dl>
      )}

      {run.stats && (
        <p className="text-muted-foreground">
          matcher: {run.stats.matcher_version} · {run.stats.total_jobs_evaluated.toLocaleString()} jobs evaluated ·{" "}
          {run.stats.jobs_excluded.toLocaleString()} excluded · {run.stats.matches_returned} matches
        </p>
      )}

      {delta && (
        <p className="text-muted-foreground">
          <Delta d={delta} /> vs {runLabel(delta.previous)} ({formatRunTime(delta.previous.created_at)}), same user and
          role
          {delta.matcherChanged && <span className="text-warn"> · different matcher version, not directly comparable</span>}
          {delta.filtersChanged && <span className="text-warn"> · different filters, so a different set of jobs</span>}
        </p>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-subtle">
          filters: {runFilters(run).join(" · ")} · issues/PRs{" "}
          {run.request.include_issues_and_prs ? "on" : "off"}
        </p>
        <button
          className="inline-flex items-center gap-1 rounded-sm text-signal underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onClick={rerun}
          type="button"
        >
          re-run in analyze
          <ArrowUpRight aria-hidden className="size-3" />
        </button>
      </div>
    </div>
  );
}

function LedgerSkeleton() {
  return (
    <div aria-hidden className="divide-y divide-hairline">
      {[0, 1, 2, 3].map((i) => (
        <div className="flex" key={i}>
          <div className="sunken w-[68px] shrink-0 border-r border-hairline" />
          <div className="flex-1">
            <ExpandableRowSkeleton lines={1} />
          </div>
        </div>
      ))}
    </div>
  );
}

export default function HistoryPage() {
  const history = useRunHistory();
  const runs = history.runs;

  return (
    <>
      <TopbarActions>
        {history.status === "ready" && (
          <span className="hidden font-mono text-mono-sm tabular-nums text-muted-foreground sm:inline">
            {history.total} runs · ledger
          </span>
        )}
        {isMockMode() && (
          <MockScenarioPicker
            get={getHistoryScenario}
            hint="History uses mock data until the backend stores analysis runs. Runs you make on Analyze in this session are added too."
            onChange={history.retry}
            scenarios={HISTORY_SCENARIOS}
            set={setHistoryScenario}
          />
        )}
      </TopbarActions>
      <h1 className="sr-only">History</h1>

      <section aria-label="Analysis runs" className="rounded-lg border border-hairline bg-surface">
        <div aria-hidden className="sunken flex rounded-t-lg border-b border-hairline font-mono text-mono-sm uppercase text-muted-foreground">
          <div className="w-[68px] shrink-0 border-r border-hairline px-3 py-2">#</div>
          <div className={cn(COLS, "flex-1 py-2 pl-4 pr-10")}>
            <span className="sm:col-span-3">run / time</span>
            <span className="hidden sm:col-span-4 sm:block">target role</span>
            <span className="text-right sm:col-span-2">score</span>
            <span className="hidden text-right sm:col-span-3 sm:block">status</span>
          </div>
        </div>

        <SkeletonSwap
          empty={
            <div className="p-4">
              <StateBlock
                action={
                  <Button asChild size="sm">
                    <Link to="/analyze">
                      <Play aria-hidden />
                      Run an analysis
                    </Link>
                  </Button>
                }
                icon={HistoryIcon}
                kind="empty"
                title="No saved runs yet"
              >
                Every analysis you run is listed here with its score, so you can see how your evidence changes.
              </StateBlock>
            </div>
          }
          error={
            <div className="p-4">
              <StateBlock kind="error" onRetry={history.retry} title="Couldn't load your runs">
                {history.error}
              </StateBlock>
            </div>
          }
          skeleton={<LedgerSkeleton />}
          status={history.status}
        >
          <ol className="divide-y divide-hairline">
            {runs.map((run, i) => {
              const delta = scoreDelta(runs, i);
              const failed = run.status === "failed";
              return (
                <li className="flex" key={run.id}>
                  <div
                    className={cn(
                      "sunken w-[68px] shrink-0 border-r border-hairline px-3 py-3 font-mono text-mono-sm tabular-nums",
                      failed ? "text-warn" : "text-subtle",
                    )}
                  >
                    {String(i + 1).padStart(2, "0")}
                  </div>
                  <ExpandableRow
                    className="min-w-0 flex-1"
                    defaultOpen={failed}
                    header={<RunHeader delta={delta} run={run} />}
                    headerIsToggle
                    toggleLabel={`Details for ${runLabel(run)}`}
                    tone={failed ? "warn" : "default"}
                    variant="ledger"
                  >
                    <RunDetail delta={delta} run={run} />
                  </ExpandableRow>
                </li>
              );
            })}
          </ol>
          {history.hasMore && (
            <div className="flex items-center justify-between border-t border-hairline px-4 py-2 font-mono text-mono-sm text-muted-foreground">
              <span>
                showing {runs.length} of {history.total}
              </span>
              <Button disabled={history.loadingMore} onClick={history.showMore} size="sm" variant="ghost">
                {history.loadingMore ? "loading…" : "show more"}
              </Button>
            </div>
          )}
        </SkeletonSwap>
      </section>
    </>
  );
}
