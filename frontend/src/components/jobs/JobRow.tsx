import { formatSalary, locationLabel, postedLabel } from "@/lib/jobs";
import { cn } from "@/lib/utils";
import type { JobPosting, MatchedJob } from "@/types/api";

/** One dense, selectable line in the job index. */
export function JobRow({
  job,
  match,
  selected,
  onSelect,
}: {
  job: JobPosting;
  match: MatchedJob | undefined;
  selected: boolean;
  onSelect: () => void;
}) {
  const facts = [locationLabel(job), formatSalary(job), postedLabel(job)].filter(Boolean).join(" · ");
  return (
    <button
      aria-current={selected ? "true" : undefined}
      className={cn(
        "flex w-full items-center justify-between gap-3 border-l-2 px-4 py-3 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        selected ? "border-l-primary bg-surface-2" : "border-l-transparent hover:bg-surface-2/60",
      )}
      onClick={onSelect}
      type="button"
    >
      <span className="min-w-0">
        <span className="block truncate text-title-md">
          {job.company} · {job.title}
        </span>
        <span className="block truncate font-mono text-mono-sm text-muted-foreground">
          {facts}
          {job.is_expired && <span className="text-danger"> · expired</span>}
        </span>
      </span>
      <span className={cn("shrink-0 font-mono text-mono-md tabular-nums", match ? (selected ? "text-signal" : "text-foreground") : "text-subtle")}>
        {match ? Math.round(match.match_score) : ""}
        {match && <span className="sr-only"> match</span>} ▸
      </span>
    </button>
  );
}
