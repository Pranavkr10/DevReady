import { ExternalLink, PanelRight, SearchX } from "lucide-react";
import { useMemo, useState } from "react";
import {
  DetailDrawer,
  ExpandableRow,
  HoverTip,
  RevealSection,
  StateBlock,
} from "@/components/interaction";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { jobInTrace, traceJob, traceLabel, type Trace } from "@/lib/trace";
import { cn } from "@/lib/utils";
import type { MatchedJob } from "@/types/api";
import { EvidenceList } from "./EvidenceList";
import { evidencePath } from "./evidence";
import { ScoreBreakdown } from "./ScoreBreakdown";
import { SectionHead } from "./SectionHead";

export interface RelaxAction {
  label: string;
  apply: () => void;
}

function useMissCounts(matches: MatchedJob[]) {
  return useMemo(() => {
    const counts = new Map<string, number>();
    for (const j of matches)
      for (const s of new Set([...j.missing_required_skills, ...j.missing_preferred_skills]))
        counts.set(s, (counts.get(s) ?? 0) + 1);
    return counts;
  }, [matches]);
}

function SkillLine({ job, missCounts, outOf }: { job: MatchedJob; missCounts: Map<string, number>; outOf: number }) {
  const missTip = (skill: string, kind: "Required" | "Preferred") =>
    `${kind} by this job. No repository shows it: missing in ${missCounts.get(skill) ?? 1} of ${outOf} matches.`;
  const gaps = [
    ...job.missing_required_skills.map((s) => ({ s, kind: "Required" as const })),
    ...job.missing_preferred_skills.map((s) => ({ s, kind: "Preferred" as const })),
  ];
  return (
    <p className="font-mono text-mono-sm text-muted-foreground" data-no-toggle>
      <span>matched: </span>
      {job.matched_skills.length === 0 && <span>none</span>}
      {job.matched_skills.map((s, i) => (
        <span key={`m-${s}`}>
          {i > 0 && ", "}
          <HoverTip
            content={
              job.evidence[s]?.length ? (
                <div className="font-mono text-[11px]">
                  <p className="mb-0.5 font-sans text-xs">Matched from</p>
                  {job.evidence[s].map((e) => (
                    <p key={evidencePath(e)}>{evidencePath(e)}</p>
                  ))}
                </div>
              ) : (
                "Matched, but no evidence was returned."
              )
            }
          >
            <span className="text-signal">{s}</span>
          </HoverTip>
        </span>
      ))}
      {gaps.length > 0 && (
        <>
          <span> · gap: </span>
          {gaps.map(({ s, kind }, i) => (
            <span key={`${kind}-${s}`}>
              {i > 0 && ", "}
              <HoverTip content={missTip(s, kind)} tone="warn">
                <span className={kind === "Required" ? "text-warn" : "text-warn/70 underline decoration-dashed underline-offset-2"}>
                  {s}
                  <span className="sr-only"> (missing, {kind.toLowerCase()})</span>
                </span>
              </HoverTip>
            </span>
          ))}
        </>
      )}
    </p>
  );
}

function JobDrawer({ job, onClose }: { job: MatchedJob | null; onClose: () => void }) {
  const evidence = job ? Object.entries(job.evidence) : [];
  return (
    <DetailDrawer
      description={
        job ? `${job.company} · ${job.location ?? "location not listed"}${job.is_remote ? " · remote" : ""}` : undefined
      }
      footer={
        job && (
          <Button asChild className="w-full">
            <a href={job.url} rel="noopener noreferrer" target="_blank">
              Open posting on {job.source}
              <ExternalLink aria-hidden />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          </Button>
        )
      }
      onOpenChange={(o) => !o && onClose()}
      open={job !== null}
      title={job?.title ?? ""}
    >
      {job && (
        <div className="space-y-5">
          <div className="flex items-baseline gap-2">
            <span className="font-mono text-3xl font-medium tabular-nums">{job.match_score.toFixed(1)}</span>
            <span className="font-mono text-xs text-subtle">match score · breakdown in the row</span>
          </div>
          <section>
            <h3 className="label-mono mb-2">Evidence for matched skills</h3>
            {evidence.length === 0 ? (
              <p className="text-[13px] text-muted-foreground">No evidence was returned for this job.</p>
            ) : (
              <div className="space-y-3">
                {evidence.map(([skill, items]) => (
                  <div key={skill}>
                    <p className="mb-1 text-[13px] font-medium">{skill}</p>
                    <EvidenceList items={items} />
                  </div>
                ))}
              </div>
            )}
          </section>
          {(job.missing_required_skills.length > 0 || job.missing_preferred_skills.length > 0) && (
            <section>
              <h3 className="label-mono mb-2">Missing</h3>
              <div className="flex flex-wrap gap-1">
                {job.missing_required_skills.map((s) => (
                  <Badge key={s} variant="miss">{s} · required</Badge>
                ))}
                {job.missing_preferred_skills.map((s) => (
                  <Badge key={s} variant="miss-soft">{s} · preferred</Badge>
                ))}
              </div>
            </section>
          )}
          <p className="text-xs leading-relaxed text-subtle">
            The match response doesn&apos;t include the job description. Open the posting for the full text.
          </p>
        </div>
      )}
    </DetailDrawer>
  );
}

export function JobMatches({
  matches,
  relax,
  trace,
  onTrace,
}: {
  matches: MatchedJob[];
  relax: RelaxAction | null;
  trace: Trace;
  onTrace: (t: Trace) => void;
}) {
  const [drawerJob, setDrawerJob] = useState<MatchedJob | null>(null);
  const missCounts = useMissCounts(matches);

  return (
    <section aria-label="Job matches" className="flex flex-col gap-3 p-4">
      <SectionHead
        aside={matches.length > 0 ? <span className="normal-case text-signal">{traceLabel(trace)}</span> : undefined}
        info="match score = 100 × (0.65 × skill overlap + 0.20 × recency + 0.15 × text similarity). Expand a row for the breakdown; open Details for evidence and the posting."
        title={`Ranked job matches · ${matches.length}`}
        tone="muted"
      />
      {matches.length === 0 ? (
        <StateBlock
          action={
            relax ? (
              <Button onClick={relax.apply} size="sm">
                {relax.label} and re-run
              </Button>
            ) : undefined
          }
          icon={SearchX}
          kind="empty"
          title="No jobs match these filters"
        >
          {relax ? "The closest relaxed search is one click away." : "Try a different target role."}
        </StateBlock>
      ) : (
        <ol className="sunken divide-y divide-hairline overflow-hidden rounded-sm border border-hairline">
          {matches.map((job, i) => (
            <RevealSection as="li" index={i} key={job.job_id} phase="jobs">
              <div
                className={cn("transition-opacity duration-150", jobInTrace(trace, job) === false && "opacity-[0.32]")}
                onBlur={() => onTrace(null)}
                onFocus={() => onTrace(traceJob(job))}
                onMouseEnter={() => onTrace(traceJob(job))}
                onMouseLeave={() => onTrace(null)}
              >
                <ExpandableRow
                  header={
                    <div className="flex items-center gap-3 py-2.5 pl-3">
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-baseline gap-x-2">
                          <span className="text-title-md">{job.company}</span>
                          <h3 className="text-body-sm text-muted-foreground">
                            {job.title}
                            {job.location && ` · ${job.location}`}
                            {job.is_remote && !/remote/i.test(job.location ?? "") && " · Remote"}
                          </h3>
                        </div>
                        <SkillLine job={job} missCounts={missCounts} outOf={matches.length} />
                      </div>
                      <Button
                        aria-label={`Details for ${job.title}`}
                        className="shrink-0"
                        onClick={() => setDrawerJob(job)}
                        size="sm"
                        variant="ghost"
                      >
                        <PanelRight aria-hidden />
                        <span className="hidden sm:inline">Details</span>
                      </Button>
                      <span className="w-10 shrink-0 text-right font-mono text-headline-md tabular-nums text-signal">
                        {job.match_score.toFixed(0)}
                      </span>
                    </div>
                  }
                  highlighted={drawerJob?.job_id === job.job_id}
                  toggleLabel={`Score breakdown for ${job.title}`}
                  variant="ledger"
                >
                  <div className="border-t border-hairline px-3 py-3">
                    <ScoreBreakdown job={job} />
                  </div>
                </ExpandableRow>
              </div>
            </RevealSection>
          ))}
        </ol>
      )}
      <JobDrawer job={drawerJob} onClose={() => setDrawerJob(null)} />
    </section>
  );
}
