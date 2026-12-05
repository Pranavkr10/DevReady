import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** The 68px mono index column every Analyze surface starts with. */
export function Gutter({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        "sunken flex w-full shrink-0 justify-between gap-2 border-b border-hairline p-3 font-mono text-mono-sm lg:w-[68px] lg:flex-col lg:justify-start lg:border-b-0 lg:border-r",
        className,
      )}
    >
      {children}
    </div>
  );
}
