import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useState } from "react";
import { useElapsedSeconds } from "@/hooks/useElapsedSeconds";
import { fade } from "@/lib/motion";
import { cn } from "@/lib/utils";

import type { ProgressStep, StepState } from "./runSteps";

function Glyph({ state }: { state: StepState }) {
  if (state === "active")
    return (
      <span className="relative grid size-3 shrink-0 place-items-center">
        <span className="animate-pulse-ring size-2 rounded-full bg-primary" />
      </span>
    );
  return (
    <span
      className={cn(
        "grid size-3 shrink-0 place-items-center",
        state === "done" && "after:size-2 after:rounded-full after:bg-primary",
        state === "pending" && "after:size-2 after:rounded-full after:border after:border-subtle",
        state === "failed" && "after:size-2 after:rotate-45 after:bg-danger",
      )}
    />
  );
}

const STATE_TEXT: Record<StepState, string> = {
  done: "done",
  active: "in progress",
  pending: "not started",
  failed: "failed",
};

/** Right-hand status column, as a terminal would print it. */
const STATUS: Record<StepState, string> = {
  done: "done",
  active: "in flight",
  pending: "queued",
  failed: "failed",
};

/**
 * Pipeline ledger with done / active / pending (+ failed). Renders exactly
 * the steps it is given; `messages` rotate under the active step as plain
 * status copy, never as fake sub-steps.
 */
export function StageProgress({
  steps,
  messages,
  title = "run status",
  showElapsed = true,
}: {
  steps: ProgressStep[];
  messages?: string[];
  title?: string;
  showElapsed?: boolean;
}) {
  const elapsed = useElapsedSeconds();
  const [msg, setMsg] = useState(0);
  const anyActive = steps.some((s) => s.state === "active");
  const current = steps.findIndex((s) => s.state === "active" || s.state === "failed");
  const position = current === -1 ? steps.filter((s) => s.state === "done").length : current + 1;

  useEffect(() => {
    if (!messages || messages.length < 2 || !anyActive) return;
    const id = window.setInterval(() => setMsg((i) => (i + 1) % messages.length), 2800);
    return () => window.clearInterval(id);
  }, [messages, anyActive]);

  return (
    <div aria-live="polite" className="font-mono text-mono-sm">
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="uppercase text-muted-foreground">{title}</span>
        <span className="tabular-nums text-signal">
          {position > 0 ? `step ${position} / ${steps.length}` : "idle"}
          {showElapsed && anyActive && <span className="text-muted-foreground"> · {elapsed}s</span>}
        </span>
      </div>
      <ol>
        {steps.map((step) => (
          <li
            className={cn(
              "flex items-start justify-between gap-3 border-b border-hairline py-1.5 last:border-b-0",
              step.state === "pending" && "opacity-60",
            )}
            key={step.id}
          >
            <div className="flex min-w-0 gap-2">
              <span className="pt-0.5">
                <Glyph state={step.state} />
              </span>
              <div className="min-w-0">
                <p
                  className={cn(
                    "lowercase",
                    step.state === "done" && "text-signal",
                    step.state === "active" && "animate-shimmer",
                    step.state === "pending" && "text-muted-foreground",
                    step.state === "failed" && "text-danger",
                  )}
                >
                  {step.label}
                  <span className="sr-only"> — {STATE_TEXT[step.state]}</span>
                </p>
                {step.detail && <p className="mt-0.5 text-muted-foreground">{step.detail}</p>}
                {step.state === "active" && messages && messages.length > 0 && (
                  <div className="relative mt-0.5 h-4 overflow-hidden">
                    <AnimatePresence initial={false} mode="wait">
                      <motion.p
                        animate={{ opacity: 1 }}
                        className="text-muted-foreground"
                        exit={{ opacity: 0 }}
                        initial={{ opacity: 0 }}
                        key={msg}
                        transition={fade.swap}
                      >
                        {messages[msg % messages.length]}
                      </motion.p>
                    </AnimatePresence>
                  </div>
                )}
              </div>
            </div>
            <span
              aria-hidden
              className={cn(
                "shrink-0 uppercase",
                step.state === "done" && "text-signal",
                step.state === "failed" && "text-danger",
                (step.state === "active" || step.state === "pending") && "text-muted-foreground",
              )}
            >
              {STATUS[step.state]}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
