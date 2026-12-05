import { HoverTip } from "@/components/interaction";
import { shortAge, skipReason } from "@/lib/activity";
import { cn } from "@/lib/utils";
import type { ProfileRepo } from "@/types/profile";

const SHADES = ["bg-primary", "bg-primary/60", "bg-primary/35", "bg-signal/20"];

/** Bytes per language as one 6px stacked bar: top four, then "other". */
export function LanguageBar({ distribution }: { distribution: Record<string, number> }) {
  const total = Object.values(distribution).reduce((a, b) => a + b, 0);
  const sorted = Object.entries(distribution).sort((a, b) => b[1] - a[1]);
  const top = sorted.slice(0, 4);
  const rest = sorted.slice(4).reduce((a, [, b]) => a + b, 0);
  const parts = [...top.map(([lang, bytes], i) => ({ lang, bytes, shade: SHADES[i] })), ...(rest ? [{ lang: "other", bytes: rest, shade: "bg-subtle/50" }] : [])];
  const pct = (b: number) => Math.round((b / total) * 100);

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-mono-sm">
        <HoverTip content="Bytes of code per language across analyzed repositories, as GitHub counts them. Forks, archived and empty repositories are left out.">
          <span className="cursor-help uppercase text-muted-foreground" tabIndex={0}>
            language distribution
          </span>
        </HoverTip>
        {total > 0 && (
          <span className="tabular-nums text-signal">{parts.map((p) => `${p.lang} ${pct(p.bytes)}%`).join(" · ")}</span>
        )}
      </div>
      {total === 0 ? (
        <p className="font-mono text-mono-sm text-subtle">No language bytes in analyzed repositories.</p>
      ) : (
        <div aria-label="Language distribution" className="flex h-1.5 w-full overflow-hidden bg-track" role="img">
          {parts.map((p) => (
            <HoverTip content={`${p.lang}: ${p.bytes.toLocaleString()} bytes (${pct(p.bytes)}%)`} key={p.lang}>
              <span className={cn("h-full", p.shade)} style={{ width: `${(p.bytes / total) * 100}%` }} />
            </HoverTip>
          ))}
        </div>
      )}
    </div>
  );
}

const WINDOW = 365;

/**
 * Where each repository's last push falls in the past year, against the
 * analyzer's activity bands (≤30d weight 1.00, ≤90d 0.85, ≤365d 0.45).
 * Built from pushed_at only: the backend reads no commit counts.
 */
export function PushTimeline({ repos, reference }: { repos: ProfileRepo[]; reference: string }) {
  // Ages are measured from the snapshot time, as the analyzer does.
  const ref = Date.parse(reference);
  const dated = repos
    .map((r) => ({ r, days: r.pushed_at ? Math.max(0, Math.floor((ref - Date.parse(r.pushed_at)) / 86_400_000)) : null }))
    .filter((x): x is { r: ProfileRepo; days: number } => x.days !== null);
  const older = dated.filter((x) => x.days > WINDOW).length;
  const x = (days: number) => `${100 - (Math.min(days, WINDOW) / WINDOW) * 100}%`;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-mono-sm">
        <HoverTip content="Each tick is one repository's last push. The analyzer weights evidence by it: 1.00 within 30 days, 0.85 within 90, 0.45 within a year, 0.20 older. Skipped repositories are hollow.">
          <span className="cursor-help uppercase text-muted-foreground" tabIndex={0}>
            last push · 52w
          </span>
        </HoverTip>
        <span className="tabular-nums text-muted-foreground">{older > 0 ? `${older} older than a year` : "all within a year"}</span>
      </div>
      <div className="relative h-8 border-b border-hairline">
        {[30, 90].map((d) => (
          <span aria-hidden className="absolute inset-y-0 w-px bg-hairline" key={d} style={{ left: x(d) }}>
            <span className="absolute -top-0.5 left-1 font-mono text-[10px] text-subtle">{d}d</span>
          </span>
        ))}
        <ul aria-label="Last push per repository">
          {dated
            .filter((d) => d.days <= WINDOW)
            .map(({ r, days }) => {
              const skipped = skipReason(r);
              const label = `${r.name}: last push ${shortAge(days)} ago${skipped ? `, skipped (${skipped})` : `, ${r.analysis!.activity_status}, weight ${r.analysis!.activity_weight.toFixed(2)}`}`;
              return (
                <li className="absolute bottom-0 -translate-x-1/2" key={r.name} style={{ left: x(days) }}>
                  <HoverTip content={label}>
                    <span
                      aria-label={label}
                      className={cn(
                        "block w-1.5 rounded-t-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        skipped ? "h-3 border border-b-0 border-subtle" : days <= 30 ? "h-7 bg-primary" : days <= 90 ? "h-5 bg-primary/60" : "h-3 bg-primary/35",
                      )}
                      role="img"
                      tabIndex={0}
                    />
                  </HoverTip>
                </li>
              );
            })}
        </ul>
      </div>
      <div className="flex justify-between font-mono text-[10px] text-subtle">
        <span>1y ago</span>
        <span>snapshot</span>
      </div>
    </div>
  );
}
