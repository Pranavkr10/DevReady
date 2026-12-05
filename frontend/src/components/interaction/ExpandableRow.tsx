import { AnimatePresence, motion } from "framer-motion";
import { ChevronDown } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { spring } from "@/lib/motion";
import { cn } from "@/lib/utils";

/**
 * Layer 2 of disclosure: in-place, low commitment. Height is measured by
 * AnimatePresence (height: "auto"), never animated by hand.
 *
 * - `headerIsToggle`: the whole header is the button (simple sections).
 * - otherwise the header may hold its own buttons/links; a chevron button
 *   toggles, and clicks on non-interactive header areas toggle too.
 */
export function ExpandableRow({
  header,
  children,
  toggleLabel,
  headerIsToggle = false,
  tone = "default",
  highlighted = false,
  variant = "row",
  defaultOpen = false,
  open: openProp,
  onOpenChange,
  className,
}: {
  header: ReactNode | ((open: boolean) => ReactNode);
  children: ReactNode;
  /** Accessible name for the chevron toggle. */
  toggleLabel: string;
  headerIsToggle?: boolean;
  /** "warn" adds a warn left border (failed runs, problems). */
  tone?: "default" | "warn";
  /** Accent left border, e.g. while this row's drawer is open. */
  highlighted?: boolean;
  /** row: rounded card row · ledger: square row inside a bordered list · bare: no chrome */
  variant?: "row" | "ledger" | "bare";
  defaultOpen?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  className?: string;
}) {
  const [inner, setInner] = useState(defaultOpen);
  const open = openProp ?? inner;
  const contentId = useId();
  const setOpen = (next: boolean) => {
    if (openProp === undefined) setInner(next);
    onOpenChange?.(next);
  };
  const head = typeof header === "function" ? header(open) : header;
  const chevron = (
    <motion.span
      animate={{ rotate: open ? 180 : 0 }}
      className="inline-grid place-items-center"
      transition={spring.snap}
    >
      <ChevronDown aria-hidden className="size-3.5" />
    </motion.span>
  );

  return (
    <div
      className={cn(
        "relative border-l-2 border-l-transparent transition-colors duration-150",
        variant === "row" && "rounded-md",
        variant === "row" && (open ? "bg-surface-2/60" : "hover:bg-surface-2/40"),
        variant === "ledger" && (open ? "border-l-primary bg-surface" : "hover:border-l-primary hover:bg-surface"),
        tone === "warn" && "border-l-warn",
        highlighted && "border-l-primary",
        className,
      )}
    >
      {headerIsToggle ? (
        <button
          aria-controls={contentId}
          aria-expanded={open}
          className="flex w-full items-center gap-2 rounded-md text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onClick={() => setOpen(!open)}
          type="button"
        >
          <span className="min-w-0 flex-1">{head}</span>
          <span className="text-muted-foreground">{chevron}</span>
          <span className="sr-only">{toggleLabel}</span>
        </button>
      ) : (
        <div
          className="flex items-start gap-1"
          onClick={(e) => {
            const t = e.target as HTMLElement;
            if (t.closest("a,button,input,select,textarea,[data-no-toggle]")) return;
            setOpen(!open);
          }}
        >
          <div className="min-w-0 flex-1 cursor-pointer">{head}</div>
          <button
            aria-controls={contentId}
            aria-expanded={open}
            aria-label={toggleLabel}
            className="mr-1 mt-2.5 grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground transition-colors hover:bg-surface-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => setOpen(!open)}
            type="button"
          >
            {chevron}
          </button>
        </div>
      )}
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            animate={{ height: "auto", opacity: 1 }}
            className="overflow-hidden"
            exit={{ height: 0, opacity: 0 }}
            id={contentId}
            initial={{ height: 0, opacity: 0 }}
            key="content"
            transition={spring.settle}
          >
            {children}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/** Loading variant: matches a collapsed row's height. */
export function ExpandableRowSkeleton({ lines = 2 }: { lines?: number }) {
  return (
    <div aria-hidden className="flex gap-3 px-3 py-3">
      <Skeleton className="h-8 w-10" />
      <div className="flex-1 space-y-2">
        {Array.from({ length: lines }, (_, i) => (
          <Skeleton className={cn("h-3", i === 0 ? "w-1/2" : "w-1/3")} key={i} />
        ))}
      </div>
    </div>
  );
}
