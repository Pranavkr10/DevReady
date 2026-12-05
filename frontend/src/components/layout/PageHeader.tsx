import type { ReactNode } from "react";

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow?: string;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        {eyebrow && <p className="label-mono mb-1 text-signal">{eyebrow}</p>}
        <h1 className="font-display text-headline-md">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-body-sm text-muted-foreground">{description}</p>}
      </div>
      {actions}
    </div>
  );
}
