import type { ReactNode } from "react";
import { summarizeFilters } from "@/lib/analysisForm";
import { cn } from "@/lib/utils";
import type { AnalysisRequest } from "@/types/analysis";

/** The collapsed form: one mono line of what was asked, and a way back. */
export function RunStrip({
  request,
  status,
  onEdit,
  disabled,
}: {
  request: AnalysisRequest;
  status: ReactNode;
  onEdit: () => void;
  disabled?: boolean;
}) {
  const filters = summarizeFilters(request.filters);
  return (
    <div className="sunken flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-hairline px-4 py-2 font-mono text-mono-sm">
      <dl className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <div>
          <dt className="sr-only">user</dt>
          <dd className="text-signal">● @{request.username}</dd>
        </div>
        <div className="flex gap-1 text-muted-foreground">
          <dt>role:</dt>
          <dd className="text-foreground">{request.target_role.toLowerCase()}</dd>
        </div>
        <div className="flex gap-1 text-muted-foreground">
          <dt className="sr-only">filters</dt>
          <dd>{filters.join(" · ")}</dd>
        </div>
        <div className="flex gap-1 text-muted-foreground">
          <dt>issues/PRs:</dt>
          <dd>{request.include_issues_and_prs ? "on" : "off"}</dd>
        </div>
      </dl>
      <div className="flex items-center gap-3">
        {status}
        <button
          className={cn(
            "rounded-sm text-signal underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            disabled && "pointer-events-none opacity-40",
          )}
          disabled={disabled}
          onClick={onEdit}
          type="button"
        >
          edit params
        </button>
      </div>
    </div>
  );
}
