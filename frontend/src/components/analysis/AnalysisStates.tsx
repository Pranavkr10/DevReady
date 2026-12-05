import { Skeleton } from "@/components/ui/skeleton";
import { Gutter } from "@/components/common/Gutter";

/** Replaces the score entirely: an explicit reason is honest, a 0 is not. */
export function InsufficientEvidence({ reason, threshold }: { reason: string; threshold: string }) {
  return (
    <div className="flex flex-col border-l-2 border-l-warn lg:flex-row">
      <Gutter>
        <span className="text-warn">no score</span>
      </Gutter>
      <div className="flex min-w-0 flex-1 flex-col gap-3 p-4 sm:p-6">
        <h2 className="font-display text-headline-md">Insufficient repository evidence</h2>
        <p className="max-w-prose text-body-md text-muted-foreground">
          DevReady can&apos;t compute a market-fit score for this profile. A score built on this little would be
          misleading, so none is shown.
        </p>
        <dl className="max-w-2xl divide-y divide-hairline rounded-sm border border-hairline font-mono text-mono-sm">
          <div className="grid gap-1 px-3 py-2 sm:grid-cols-[6rem_1fr]">
            <dt className="text-muted-foreground">found</dt>
            <dd>{reason}</dd>
          </div>
          <div className="grid gap-1 px-3 py-2 sm:grid-cols-[6rem_1fr]">
            <dt className="text-muted-foreground">needed</dt>
            <dd className="text-warn">{threshold}</dd>
          </div>
        </dl>
      </div>
    </div>
  );
}

/** Layout-matched skeleton for the results split. */
export function ResultsSkeleton() {
  return (
    <div aria-hidden className="flex flex-col lg:flex-row">
      <Gutter>
        <Skeleton className="h-3 w-10" />
        <Skeleton className="h-3 w-8" />
      </Gutter>
      <div className="flex w-full shrink-0 flex-col gap-4 border-b border-hairline p-4 lg:w-[300px] lg:border-b-0 lg:border-r">
        <Skeleton className="h-3 w-28" />
        <Skeleton className="h-10 w-24" />
        <Skeleton className="h-1.5 w-full" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-2/3" />
      </div>
      <div className="flex min-w-0 flex-1 flex-col divide-y divide-hairline">
        {[4, 2].map((rows, k) => (
          <div className="space-y-2.5 p-4" key={k}>
            <Skeleton className="h-3 w-48" />
            {Array.from({ length: rows }, (_, i) => (
              <div className="flex items-center justify-between gap-3 pl-3" key={i}>
                <Skeleton className="h-3 w-40" />
                <Skeleton className="h-1.5 w-28" />
              </div>
            ))}
          </div>
        ))}
        <div className="space-y-2 p-4">
          <Skeleton className="h-3 w-40" />
          {[0, 1, 2].map((i) => (
            <Skeleton className="h-12 w-full" key={i} />
          ))}
        </div>
      </div>
    </div>
  );
}
