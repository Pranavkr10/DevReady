import { Badge } from "@/components/ui/badge";
import type { EvidenceItem } from "@/types/api";
import { evidencePath, sourceLabel } from "./evidence";

/** Full evidence rows for drawers: path, source, recency and weight. */
export function EvidenceList({ items }: { items: EvidenceItem[] }) {
  return (
    <ul className="divide-y divide-hairline rounded-md border border-hairline">
      {items.map((e) => (
        <li className="flex items-start justify-between gap-3 px-3 py-2.5" key={`${e.repo_name}-${e.source}-${e.filename}`}>
          <div className="min-w-0">
            <p className="truncate font-mono text-[12px]">{evidencePath(e)}</p>
            <p className="mt-0.5 font-mono text-[11px] text-subtle">
              {sourceLabel(e)}
              {e.days_since_push !== null && ` · pushed ${e.days_since_push}d ago`}
            </p>
          </div>
          <div className="flex shrink-0 flex-col items-end gap-1">
            <Badge variant={e.activity_status === "active" ? "match" : "neutral"}>{e.activity_status}</Badge>
            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
              w {e.activity_weight.toFixed(2)}
            </span>
          </div>
        </li>
      ))}
    </ul>
  );
}
