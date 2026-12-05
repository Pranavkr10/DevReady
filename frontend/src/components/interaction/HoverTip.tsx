import { AnimatePresence, motion } from "framer-motion";
import {
  cloneElement,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { spring } from "@/lib/motion";
import { cn } from "@/lib/utils";

interface Pos {
  x: number;
  y: number;
  /** Anchored to the element (keyboard focus) rather than the cursor. */
  anchored: boolean;
}

const OFFSET = 12;

type Placement = Partial<Record<"left" | "right" | "top" | "bottom", number>>;

function placement(pos: Pos): Placement {
  const style: Placement = {};
  const flipX = pos.x > window.innerWidth - 340;
  const flipY = pos.y > window.innerHeight - 200;
  if (flipX) style.right = window.innerWidth - pos.x + (pos.anchored ? 0 : OFFSET);
  else style.left = pos.x + (pos.anchored ? 0 : OFFSET);
  if (flipY) style.bottom = window.innerHeight - pos.y + OFFSET;
  else style.top = pos.y + (pos.anchored ? 6 : OFFSET + 4);
  return style;
}

/**
 * Layer 1 of disclosure: zero-commitment preview.
 * Shows after ~120ms, follows the cursor, dismisses on scroll or Esc, and
 * anchors to the element on keyboard focus. Use for small facts only —
 * never job details or full breakdowns.
 */
export function HoverTip({
  content,
  children,
  tone = "default",
  delay = 120,
  disabled = false,
}: {
  content: ReactNode;
  children: ReactElement;
  /** "warn" for absent data, e.g. "No repository evidence found". */
  tone?: "default" | "warn";
  delay?: number;
  disabled?: boolean;
}) {
  const id = useId();
  const [pos, setPos] = useState<Pos | null>(null);
  const pending = useRef<Pos | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const hide = useCallback(() => {
    window.clearTimeout(timer.current);
    pending.current = null;
    setPos(null);
  }, []);

  const schedule = (p: Pos) => {
    pending.current = p;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setPos(pending.current), delay);
  };

  useEffect(() => {
    if (!pos) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && hide();
    window.addEventListener("scroll", hide, true);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [pos, hide]);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  if (disabled) return children;

  // Only aria wiring goes on the child; events live on a display:contents
  // wrapper so no ref-reading closures are handed to cloneElement.
  const trigger = cloneElement(children as ReactElement<Record<string, unknown>>, {
    "aria-describedby": pos ? id : undefined,
  });

  return (
    <>
      <span
        className="contents"
        onBlur={hide}
        onFocus={(e) => {
          const el = e.target as HTMLElement;
          if (!el.matches(":focus-visible")) return;
          const r = el.getBoundingClientRect();
          schedule({ x: r.left, y: r.bottom, anchored: true });
        }}
        onMouseEnter={(e) => schedule({ x: e.clientX, y: e.clientY, anchored: false })}
        onMouseLeave={hide}
        onMouseMove={(e) => {
          const p = { x: e.clientX, y: e.clientY, anchored: false };
          if (pos) setPos(p);
          else if (pending.current) pending.current = p;
        }}
      >
        {trigger}
      </span>
      {createPortal(
        <AnimatePresence>
          {pos && (
            <motion.div
              animate={{ opacity: 1, scale: 1 }}
              className={cn(
                "pointer-events-none fixed z-[70] max-w-xs rounded-md border bg-surface-2 px-2.5 py-2 text-xs leading-relaxed",
                tone === "warn" ? "border-warn/40 text-warn" : "border-hairline-strong text-foreground",
              )}
              exit={{ opacity: 0, scale: 0.98 }}
              id={id}
              initial={{ opacity: 0, scale: 0.96 }}
              role="tooltip"
              style={placement(pos)}
              transition={spring.snap}
            >
              {content}
            </motion.div>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}
