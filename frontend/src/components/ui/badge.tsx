import { cva, type VariantProps } from "class-variance-authority";
import * as React from "react";
import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded border px-1.5 py-px font-mono text-[11px] leading-[18px]",
  {
    variants: {
      variant: {
        neutral: "border-hairline-strong text-muted-foreground",
        match: "border-positive/25 bg-positive/10 text-positive",
        miss: "border-warn/30 bg-warn/10 text-warn",
        "miss-soft": "border-dashed border-warn/40 text-warn/90",
        accent: "border-primary/30 bg-accent text-accent-foreground",
        danger: "border-danger/30 bg-danger/10 text-danger",
      },
    },
    defaultVariants: { variant: "neutral" },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
