import type { ReactNode } from "react";
import { HoverTip } from "@/components/interaction";
import { cn } from "@/lib/utils";

/** Mono section label: "● TITLE · QUALIFIER", with an aside on the right. */
export function SectionHead({
  title,
  tone = "signal",
  aside,
  info,
}: {
  title: string;
  tone?: "signal" | "warn" | "muted";
  aside?: ReactNode;
  info?: ReactNode;
}) {
  const label = (
    <h2
      className={cn(
        "font-mono text-mono-sm uppercase",
        tone === "signal" && "text-signal",
        tone === "warn" && "text-warn",
        tone === "muted" && "text-muted-foreground",
        info && "cursor-help rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
      tabIndex={info ? 0 : undefined}
    >
      <span aria-hidden>● </span>
      {title}
    </h2>
  );
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      {info ? <HoverTip content={info}>{label}</HoverTip> : label}
      {aside && <span className="font-mono text-mono-sm uppercase text-muted-foreground">{aside}</span>}
    </div>
  );
}
