import { BriefcaseBusiness, ChevronLeft, ChevronRight, Search, SearchX } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Gutter } from "@/components/common/Gutter";
import { MockScenarioPicker } from "@/components/common/MockScenarioPicker";
import { DetailDrawer, ExpandableRowSkeleton, SkeletonSwap, StateBlock } from "@/components/interaction";
import { ApplyLink, JobReader } from "@/components/jobs/JobReader";
import { JobRow } from "@/components/jobs/JobRow";
import { TopbarActions } from "@/components/layout/TopbarActions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { JOBS_PAGE_SIZE, useJobList } from "@/hooks/useJobList";
import { useLatestAnalysis } from "@/hooks/useLatestAnalysis";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { isMockMode } from "@/lib/env";
import { cn } from "@/lib/utils";
import { getJobsScenario, JOBS_SCENARIOS, setJobsScenario } from "@/mocks/jobs";
import type { JobListParams, MatchedJob } from "@/types/api";

function Toggle({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: string }) {
  return (
    <button
      aria-pressed={pressed}
      className={cn(
        "rounded-sm border px-2 py-1 font-mono text-mono-sm transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        pressed ? "border-signal bg-accent text-signal" : "border-hairline text-muted-foreground hover:text-foreground",
      )}
      onClick={onClick}
      type="button"
    >
      {children}
    </button>
  );
}

function ListSkeleton() {
  return (
    <div aria-hidden className="divide-y divide-hairline">
      {Array.from({ length: 6 }, (_, i) => (
        <ExpandableRowSkeleton key={i} lines={2} />
      ))}
    </div>
  );
}

export default function JobsPage() {
  const [params, setParams] = useSearchParams();
  const keyword = params.get("q") ?? "";
  const location = params.get("loc") ?? "";
  const remote = params.get("remote") === "1";
  const includeExpired = params.get("expired") === "1";
  const page = Math.max(0, Number(params.get("page") ?? "0") || 0);
  const selectedId = params.get("job");

  // Text inputs update the URL (and the request) 300ms after typing stops.
  const [draft, setDraft] = useState({ q: keyword, loc: location });
  const update = (patch: Record<string, string | null>, resetPage = true) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(patch)) {
          if (v) next.set(k, v);
          else next.delete(k);
        }
        if (resetPage) next.delete("page");
        return next;
      },
      { replace: true },
    );
  useEffect(() => {
    if (draft.q.trim() === keyword && draft.loc.trim() === location) return;
    const id = window.setTimeout(() => update({ q: draft.q.trim() || null, loc: draft.loc.trim() || null, job: null }), 300);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- update is recreated each render; inputs drive this
  }, [draft]);

  const query: JobListParams = {
    keyword: keyword || undefined,
    location: location || undefined,
    remote: remote ? true : undefined,
    include_expired: includeExpired || undefined,
    offset: page * JOBS_PAGE_SIZE,
  };
  const list = useJobList(query);

  const latest = useLatestAnalysis();
  const matchById = useMemo(
    () => new Map<string, MatchedJob>((latest?.result.match.matches ?? []).map((m) => [m.job_id, m])),
    [latest],
  );
  const have = useMemo(
    () => (latest ? new Set(latest.result.match.demonstrated_skills) : null),
    [latest],
  );

  const wide = useMediaQuery("(min-width: 1024px)");
  // Wide screens always show a posting in the reader; narrow ones open a drawer on demand.
  const selected = list.jobs.find((j) => j.id === selectedId) ?? (wide ? list.jobs[0] : undefined);
  const select = (id: string | null) => update({ job: id }, false);

  const from = list.total === 0 ? 0 : list.offset + 1;
  const to = list.offset + list.jobs.length;
  const lastPage = Math.max(0, Math.ceil(list.total / JOBS_PAGE_SIZE) - 1);

  const reader = selected && (
    <JobReader have={have} job={selected} match={matchById.get(selected.id)} />
  );

  return (
    <>
      <TopbarActions>
        {list.status === "ready" && (
          <span className="hidden font-mono text-mono-sm tabular-nums text-muted-foreground sm:inline">
            {list.total} stored · GET /jobs
          </span>
        )}
        {isMockMode() && (
          <MockScenarioPicker
            get={getJobsScenario}
            hint="Mock mode is on, so these are sample postings. Turn mocks off (VITE_USE_MOCKS=false) to list real jobs from GET /api/v1/jobs."
            onChange={list.retry}
            scenarios={JOBS_SCENARIOS}
            set={setJobsScenario}
          />
        )}
      </TopbarActions>
      <h1 className="sr-only">Jobs</h1>

      <section aria-label="Job postings" className="flex min-h-[640px] flex-col rounded-lg border border-hairline bg-surface lg:flex-row">
        <Gutter>
          <span className="text-subtle">idx</span>
          <span className="tabular-nums text-subtle">{list.status === "ready" ? list.total : "—"}</span>
        </Gutter>

        <div className="flex min-w-0 flex-1 flex-col border-hairline lg:border-r">
          <div className="sunken flex flex-col gap-2 border-b border-hairline p-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[160px] flex-[2]">
                <Search aria-hidden className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-subtle" />
                <Input
                  aria-label="Search title, company or description"
                  className="h-8 pl-7 font-mono text-mono-sm"
                  onChange={(e) => setDraft((d) => ({ ...d, q: e.target.value }))}
                  placeholder="filter role, company, description…"
                  type="search"
                  value={draft.q}
                />
              </div>
              <Input
                aria-label="Location"
                className="h-8 min-w-[120px] flex-1 font-mono text-mono-sm"
                onChange={(e) => setDraft((d) => ({ ...d, loc: e.target.value }))}
                placeholder="location"
                value={draft.loc}
              />
              <Toggle onClick={() => update({ remote: remote ? null : "1", job: null })} pressed={remote}>
                remote
              </Toggle>
              <Toggle onClick={() => update({ expired: includeExpired ? null : "1", job: null })} pressed={includeExpired}>
                expired
              </Toggle>
            </div>
            <p className="font-mono text-mono-sm text-subtle">
              {latest ? (
                <>
                  scores from your latest analysis ·{" "}
                  <span className="text-signal">@{latest.request.username}</span> ·{" "}
                  {latest.request.target_role.toLowerCase()} · {matchById.size} scored
                </>
              ) : (
                <>
                  no scores yet ·{" "}
                  <Link className="text-signal underline-offset-2 hover:underline" to="/analyze">
                    run an analysis
                  </Link>{" "}
                  to score these jobs
                </>
              )}
            </p>
          </div>

          <div className={cn("flex-1 transition-opacity duration-150", list.refreshing && "opacity-60")}>
            <SkeletonSwap
              empty={
                <div className="p-4">
                  {keyword || location || remote ? (
                    <StateBlock
                      action={
                        <Button
                          onClick={() => {
                            setDraft({ q: "", loc: "" });
                            update({ q: null, loc: null, remote: null, job: null });
                          }}
                          size="sm"
                          variant="outline"
                        >
                          Clear filters
                        </Button>
                      }
                      icon={SearchX}
                      kind="empty"
                      title="No stored jobs match these filters"
                    >
                      Search matches title, company and description. Location matches part of the posting&apos;s
                      location, including country names in German or English.
                    </StateBlock>
                  ) : (
                    <StateBlock icon={BriefcaseBusiness} kind="empty" title="No jobs stored yet">
                      Postings appear once the backend syncs the job feed (POST /api/v1/jobs/sync, run by an operator).
                    </StateBlock>
                  )}
                </div>
              }
              error={
                <div className="p-4">
                  <StateBlock kind="error" onRetry={list.retry} title="Couldn't load jobs">
                    {list.error}
                  </StateBlock>
                </div>
              }
              skeleton={<ListSkeleton />}
              status={list.status}
            >
              <ul aria-label="Jobs" className="divide-y divide-hairline">
                {list.jobs.map((job) => (
                  <li key={job.id}>
                    <JobRow
                      job={job}
                      match={matchById.get(job.id)}
                      onSelect={() => select(job.id)}
                      selected={selected?.id === job.id}
                    />
                  </li>
                ))}
              </ul>
            </SkeletonSwap>
          </div>

          {list.status === "ready" && (
            <nav
              aria-label="Pages"
              className="flex items-center justify-between gap-3 border-t border-hairline px-4 py-2 font-mono text-mono-sm text-muted-foreground"
            >
              <span className="tabular-nums">
                {from}–{to} of {list.total}
              </span>
              <span className="flex gap-1">
                <Button
                  aria-label="Previous page"
                  disabled={page === 0 || list.refreshing}
                  onClick={() => update({ page: String(page - 1), job: null }, false)}
                  size="icon"
                  variant="ghost"
                >
                  <ChevronLeft aria-hidden />
                </Button>
                <Button
                  aria-label="Next page"
                  disabled={page >= lastPage || list.refreshing}
                  onClick={() => update({ page: String(page + 1), job: null }, false)}
                  size="icon"
                  variant="ghost"
                >
                  <ChevronRight aria-hidden />
                </Button>
              </span>
            </nav>
          )}
        </div>

        {wide && (
          <aside
            aria-label="Job details"
            className="sunken flex w-[440px] shrink-0 flex-col justify-between gap-4 self-stretch rounded-r-lg p-6"
          >
            <div className="sticky top-[68px] flex flex-col gap-4">
              {reader ?? (
                <p className="text-body-sm text-muted-foreground">
                  {list.status === "loading" ? "Loading postings…" : "No posting selected."}
                </p>
              )}
              {selected && (
                <div className="border-t border-hairline pt-3">
                  <ApplyLink job={selected} />
                </div>
              )}
            </div>
          </aside>
        )}
      </section>

      {!wide && (
        <DetailDrawer
          footer={selected && <ApplyLink job={selected} />}
          onOpenChange={(open) => !open && select(null)}
          open={Boolean(selected)}
          title={selected ? `${selected.company} · ${selected.title}` : ""}
        >
          {reader}
        </DetailDrawer>
      )}
    </>
  );
}
