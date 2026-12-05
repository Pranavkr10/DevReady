import type { ReactNode } from "react";
import { Label } from "@/components/ui/label";

export function FormField({
  id,
  label,
  hint,
  error,
  children,
}: {
  id: string;
  label: string;
  hint?: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1">
      <Label className="text-[12px] font-medium text-muted-foreground" htmlFor={id}>
        {label}
      </Label>
      {children}
      {error ? (
        <p className="text-[12px] text-danger" id={`${id}-error`}>
          {error}
        </p>
      ) : hint ? (
        <p className="text-[12px] text-subtle" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}
