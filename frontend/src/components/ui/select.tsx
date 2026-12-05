import * as React from "react";
import { cn } from "@/lib/utils";

/** Native select styled to match Input: accessible and dependency-free. */
export const NativeSelect = React.forwardRef<
  HTMLSelectElement,
  React.SelectHTMLAttributes<HTMLSelectElement>
>(({ className, children, ...props }, ref) => (
  <select
    className={cn(
      "flex h-9 w-full rounded-sm border border-hairline bg-sunken px-2.5 text-[13px] transition-colors duration-150 hover:border-hairline-strong focus-visible:border-primary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary disabled:cursor-not-allowed disabled:opacity-50",
      className,
    )}
    ref={ref}
    {...props}
  >
    {children}
  </select>
));
NativeSelect.displayName = "NativeSelect";
