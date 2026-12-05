import * as Dialog from "@radix-ui/react-dialog";
import { AnimatePresence, motion } from "framer-motion";
import { X } from "lucide-react";
import { useRef, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { spring } from "@/lib/motion";
import type { AsyncStatus } from "./SkeletonSwap";
import { StateBlock } from "./StateBlock";

/**
 * Layer 4 of disclosure: the deep dive. Right-side sheet on the settle
 * spring with a fading backdrop. Never use it for a score breakdown.
 */
export function DetailDrawer({
  open,
  onOpenChange,
  title,
  description,
  status = "ready",
  emptyTitle = "Nothing to show",
  emptyText,
  onRetry,
  errorText,
  footer,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  status?: AsyncStatus;
  emptyTitle?: string;
  emptyText?: ReactNode;
  onRetry?: () => void;
  errorText?: ReactNode;
  footer?: ReactNode;
  children?: ReactNode;
}) {
  // No Dialog.Trigger is used, so return focus to whatever opened the drawer.
  const opener = useRef<HTMLElement | null>(null);
  const body =
    status === "loading" ? (
      <div aria-busy="true" className="space-y-3">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-5/6" />
        <Skeleton className="h-24 w-full" />
      </div>
    ) : status === "error" ? (
      <StateBlock kind="error" onRetry={onRetry} title="Couldn't load these details">
        {errorText}
      </StateBlock>
    ) : status === "empty" ? (
      <StateBlock kind="empty" title={emptyTitle}>
        {emptyText}
      </StateBlock>
    ) : (
      children
    );

  return (
    <Dialog.Root onOpenChange={onOpenChange} open={open}>
      <AnimatePresence>
        {open && (
          <Dialog.Portal forceMount>
            <Dialog.Overlay asChild forceMount>
              <motion.div
                animate={{ opacity: 1 }}
                className="fixed inset-0 z-50 bg-black/60"
                exit={{ opacity: 0 }}
                initial={{ opacity: 0 }}
                transition={{ duration: 0.18 }}
              />
            </Dialog.Overlay>
            <Dialog.Content
              asChild
              forceMount
              onCloseAutoFocus={(e) => {
                if (opener.current?.isConnected) {
                  e.preventDefault();
                  opener.current.focus();
                }
              }}
              onOpenAutoFocus={() => {
                opener.current = document.activeElement as HTMLElement | null;
              }}
            >
              <motion.aside
                animate={{ x: 0 }}
                className="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-hairline bg-surface focus:outline-none"
                exit={{ x: "100%" }}
                initial={{ x: "100%" }}
                transition={spring.settle}
              >
                <header className="flex items-start justify-between gap-4 border-b border-hairline px-5 py-4">
                  <div className="min-w-0">
                    <Dialog.Title className="font-semibold leading-snug">{title}</Dialog.Title>
                    <Dialog.Description
                      className={description ? "mt-1 font-mono text-xs text-muted-foreground" : "sr-only"}
                    >
                      {description ?? "Details"}
                    </Dialog.Description>
                  </div>
                  <Dialog.Close asChild>
                    <Button aria-label="Close" size="icon" variant="ghost">
                      <X aria-hidden />
                    </Button>
                  </Dialog.Close>
                </header>
                <div className="flex-1 overflow-y-auto px-5 py-4">{body}</div>
                {footer && status === "ready" && (
                  <footer className="border-t border-hairline px-5 py-3">{footer}</footer>
                )}
              </motion.aside>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </AnimatePresence>
    </Dialog.Root>
  );
}
