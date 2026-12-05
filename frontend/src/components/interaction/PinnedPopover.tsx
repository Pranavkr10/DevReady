import * as Popover from "@radix-ui/react-popover";
import { AnimatePresence, motion } from "framer-motion";
import {
  cloneElement,
  useEffect,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import { spring } from "@/lib/motion";

type Mode = "closed" | "preview" | "pinned";

/**
 * Hover previews, click commits. Hovering the trigger shows a preview;
 * clicking pins it until an outside click or Esc. Keyboard users pin with
 * Enter/Space and get focus moved into the content.
 */
export function PinnedPopover({
  trigger,
  children,
  label,
  emptyText = "Nothing to show yet.",
  side = "bottom",
  align = "center",
  openOnHover = true,
  onOpenChange,
}: {
  trigger: ReactElement<Record<string, unknown>>;
  children?: ReactNode;
  /** Short mono caption shown in the popover header. */
  label: string;
  emptyText?: string;
  side?: "top" | "bottom" | "left" | "right";
  align?: "start" | "center" | "end";
  openOnHover?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const [mode, setMode] = useState<Mode>("closed");
  const anchor = useRef<HTMLSpanElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const open = mode !== "closed";

  useEffect(() => {
    onOpenChange?.(open);
  }, [open, onOpenChange]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const enter = () => {
    if (!openOnHover) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(
      () => setMode((m) => (m === "closed" ? "preview" : m)),
      120,
    );
  };
  const leave = () => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMode((m) => (m === "preview" ? "closed" : m)), 140);
  };
  const toggle = () => {
    window.clearTimeout(timer.current);
    setMode((m) => (m === "pinned" ? "closed" : "pinned"));
  };

  // The trigger's click bubbles to the anchor, which toggles the pin.
  const triggerEl = cloneElement(trigger, { "aria-expanded": open, "aria-haspopup": "dialog" });

  return (
    <Popover.Root onOpenChange={(o) => !o && setMode("closed")} open={open}>
      <Popover.Anchor asChild>
        <span className="inline-flex" onClick={toggle} onMouseEnter={enter} onMouseLeave={leave} ref={anchor}>
          {triggerEl}
        </span>
      </Popover.Anchor>
      <AnimatePresence>
        {open && (
          <Popover.Portal forceMount>
            <Popover.Content
              align={align}
              asChild
              forceMount
              onEscapeKeyDown={() => anchor.current?.querySelector<HTMLElement>("button,[tabindex]")?.focus()}
              onInteractOutside={(e) => {
                if (anchor.current?.contains(e.target as Node)) e.preventDefault();
              }}
              onMouseEnter={() => window.clearTimeout(timer.current)}
              onMouseLeave={leave}
              onOpenAutoFocus={(e) => mode !== "pinned" && e.preventDefault()}
              side={side}
              sideOffset={8}
            >
              <motion.div
                animate={{ opacity: 1, y: 0 }}
                className="z-50 w-72 rounded-md border border-hairline-strong bg-surface-2 p-3 text-xs focus:outline-none"
                exit={{ opacity: 0, y: -4 }}
                initial={{ opacity: 0, y: -4 }}
                transition={spring.snap}
              >
                <div className="mb-2 flex items-center justify-between gap-3">
                  <span className="label-mono">{label}</span>
                  <span className="font-mono text-[10px] text-subtle">
                    {mode === "pinned" ? "pinned · esc to close" : "click to pin"}
                  </span>
                </div>
                {children ?? <p className="text-muted-foreground">{emptyText}</p>}
              </motion.div>
            </Popover.Content>
          </Popover.Portal>
        )}
      </AnimatePresence>
    </Popover.Root>
  );
}
