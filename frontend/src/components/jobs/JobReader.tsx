import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import { HoverTip } from "@/components/interaction";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { formatSalary, locationLabel, postedLabel } from "@/lib/jobs";
import type { JobPosting, MatchedJob } from "@/types/api";

function Skills({ title, skills, have, kind }: { title: string; skills: string[]; have: Set<string> | null; kind: "required" | "preferred" }) {
  if (skills.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <span className="label-mono">{title}</span>
      <ul className="flex flex-wrap gap-1">
        {skills.map((s) => {
          const variant = !have ? "neutral" : have.has(s) ? "match" : kind === "required" ? "miss" : "miss-soft";
          const state = !have ? "" : have.has(s) ? "you have this" : "missing";
          return (
            <li key={s}>
              <Badge variant={variant}>
                {s}
                {state && <span className="sr-only"> ({state})</span>}
              </Badge>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * Everything about one posting. Rendered in the persistent reader on wide
 * screens and inside a DetailDrawer on narrow ones.
 */
export function JobReader({
  job,
  match,
  have,
}: {
  job: JobPosting;
  /** From the latest analysis, when it scored this posting. */
  match: MatchedJob | undefined;
  /** Demonstrated skills from the latest analysis; null without one. */
  have: Set<string> | null;
}) {
  const salary = formatSalary(job);
  const facts = [locationLabel(job), job.employment_types.join(", ") || null, salary].filter(Boolean);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-3 border-b border-hairline pb-2 font-mono text-mono-sm uppercase">
        <span className="truncate text-signal">
          {job.company}
          {match && ` · ${Math.round(match.match_score)} match`}
        </span>
        <span className="shrink-0 text-muted-foreground">
          <time dateTime={job.published_at ?? job.first_seen_at} title={formatDateTime(job.published_at ?? job.first_seen_at)}>
            {postedLabel(job)}
          </time>
        </span>
      </div>

      <div>
        <h2 className="font-display text-[22px] font-semibold leading-7 tracking-tight">{job.title}</h2>
        <p className="mt-1 font-mono text-mono-sm text-muted-foreground">{facts.join(" · ")}</p>
        {job.is_expired && (
          <Badge className="mt-2" variant="danger">
            expired {formatDateTime(job.expires_at)}
          </Badge>
        )}
      </div>

      {job.required_skills.length + job.preferred_skills.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">No skills were recognised in this posting.</p>
      ) : (
        <div className="flex flex-col gap-3">
          <Skills have={have} kind="required" skills={job.required_skills} title="required skills" />
          <Skills have={have} kind="preferred" skills={job.preferred_skills} title="preferred skills" />
          {have ? (
            <HoverTip content="Green: shown in your repositories. Amber: missing (dashed when only preferred). From your latest analysis this session.">
              <p className="w-fit cursor-help font-mono text-mono-sm text-subtle" tabIndex={0}>
                compared with your latest analysis
              </p>
            </HoverTip>
          ) : (
            <p className="font-mono text-mono-sm text-subtle">
              <Link className="text-signal underline-offset-2 hover:underline" to="/analyze">
                run an analysis
              </Link>{" "}
              to see which of these you have
            </p>
          )}
        </div>
      )}

      <div className="flex flex-col gap-1.5 border-t border-hairline pt-3">
        <span className="label-mono">description</span>
        <p className="whitespace-pre-line text-pretty text-body-md leading-relaxed text-muted-foreground">
          {job.description_clean || "The source gave no description."}
        </p>
      </div>
    </div>
  );
}

/** Apply link: always the posting's own page, in a new tab. */
export function ApplyLink({ job }: { job: JobPosting }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="font-mono text-mono-sm uppercase text-muted-foreground">via {job.source}</span>
      <Button asChild size="sm">
        <a href={job.url} rel="noopener noreferrer" target="_blank">
          Apply
          <ExternalLink aria-hidden />
          <span className="sr-only">at {job.company} on {job.source} (opens in a new tab)</span>
        </a>
      </Button>
    </div>
  );
}
