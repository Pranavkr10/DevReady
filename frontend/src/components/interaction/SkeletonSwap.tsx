import { AnimatePresence, motion } from "framer-motion";
import type { ReactNode } from "react";
import { fade } from "@/lib/motion";
import { cn } from "@/lib/utils";

export type AsyncStatus = "loading" | "ready" | "empty" | "error";

/**
 * Every async surface goes through this: a layout-matched skeleton
 * crossfades (180ms) into content, an empty state or an error. Both layers
 * share one grid cell, so the swap never jumps.
 */
export function SkeletonSwap({
  status,
  skeleton,
  empty,
  error,
  children,
  className,
}: {
  status: AsyncStatus;
  skeleton: ReactNode;
  empty: ReactNode;
  error: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const view =
    status === "loading" ? skeleton : status === "empty" ? empty : status === "error" ? error : children;
  return (
    <div className={cn("grid [&>*]:[grid-area:1/1]", className)}>
      <AnimatePresence initial={false}>
        <motion.div
          animate={{ opacity: 1 }}
          aria-busy={status === "loading" || undefined}
          className="min-w-0"
          exit={{ opacity: 0 }}
          initial={{ opacity: 0 }}
          key={status}
          transition={fade.swap}
        >
          {view}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
