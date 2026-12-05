import type { ReactNode } from "react";
import { HoverTip } from "@/components/interaction";
import { cn } from "@/lib/utils";
import { Info } from "lucide-react";

/** Dense result panel: title row with a mono meta caption and optional explainer. */
export function Panel({
  title,
  meta,
  info,
  children,
  className,
  bodyClassName,
}: {
  title: string;
  meta?: ReactNode;
  info?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={cn("surface", className)}>
      <header className="flex items-center gap-2 border-b border-hairline px-4 py-2.5">
        <h2 className="text-[13px] font-medium">{title}</h2>
        {info && (
          <HoverTip content={info}>
            <button
              aria-label={`About ${title.toLowerCase()}`}
              className="grid size-4 place-items-center rounded text-subtle transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              type="button"
            >
              <Info aria-hidden className="size-3.5" />
            </button>
          </HoverTip>
        )}
        {meta && <span className="ml-auto truncate font-mono text-[11px] text-subtle">{meta}</span>}
      </header>
      <div className={cn("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}
