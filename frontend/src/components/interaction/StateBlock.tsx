import { AlertTriangle, Inbox, RotateCcw, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * The shared empty / error variant every primitive falls back to.
 * Empty states always offer a next action when one exists; errors offer retry.
 */
export function StateBlock({
  kind,
  title,
  children,
  action,
  onRetry,
  icon,
  className,
}: {
  kind: "empty" | "error";
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  onRetry?: () => void;
  icon?: LucideIcon;
  className?: string;
}) {
  const Icon = icon ?? (kind === "error" ? AlertTriangle : Inbox);
  return (
    <div
      className={cn(
        "rounded-lg border px-5 py-8 text-center",
        kind === "error" ? "border-danger/30 bg-danger/[0.04]" : "border-dashed border-hairline-strong",
        className,
      )}
      role={kind === "error" ? "alert" : undefined}
    >
      <Icon
        aria-hidden
        className={cn("mx-auto mb-3 size-5", kind === "error" ? "text-danger" : "text-subtle")}
      />
      <p className="text-sm font-medium">{title}</p>
      {children && (
        <div className="mx-auto mt-1 max-w-md text-[13px] leading-relaxed text-muted-foreground">
          {children}
        </div>
      )}
      {(action || onRetry) && (
        <div className="mt-4 flex justify-center gap-2">
          {onRetry && (
            <Button onClick={onRetry} size="sm" variant="outline">
              <RotateCcw aria-hidden />
              Try again
            </Button>
          )}
          {action}
        </div>
      )}
    </div>
  );
}
