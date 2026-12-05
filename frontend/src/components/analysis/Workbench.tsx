import { runSteps, StageProgress } from "@/components/interaction";
import type { AnalysisFormValues } from "@/types/analysis";
import { AnalysisForm } from "./AnalysisForm";
import { Gutter } from "@/components/common/Gutter";

export interface LastRun {
  username: string;
  role: string;
  /** null when evidence was insufficient for a score. */
  score: number | null;
}

/** Resting state: the form, with a live instrument panel beside it. */
export function Workbench({
  values,
  onSubmit,
  onCancel,
  isSubmitting,
  lastRun,
}: {
  values: AnalysisFormValues;
  onSubmit: (v: AnalysisFormValues) => void;
  onCancel?: () => void;
  isSubmitting: boolean;
  lastRun: LastRun | null;
}) {
  return (
    <div className="flex flex-col lg:flex-row">
      <Gutter>
        <span className="text-signal">form</span>
        <span className="tabular-nums text-subtle">01</span>
      </Gutter>

      <div className="min-w-0 flex-1 border-b border-hairline lg:border-b-0 lg:border-r">
        <AnalysisForm initialValues={values} isSubmitting={isSubmitting} onCancel={onCancel} onSubmit={onSubmit} />
      </div>

      <aside aria-label="Run details" className="sunken flex w-full shrink-0 flex-col divide-y divide-hairline lg:w-[340px]">
        <div className="flex flex-col gap-1 p-4">
          <span className="label-mono">last run · this session</span>
          {lastRun ? (
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-display text-[28px] font-semibold leading-8 tabular-nums">
                {lastRun.score === null ? "—" : Math.round(lastRun.score)}
              </span>
              <span className="truncate font-mono text-mono-sm text-muted-foreground">
                @{lastRun.username} · {lastRun.role.toLowerCase()}
              </span>
            </div>
          ) : (
            <p className="text-body-sm text-muted-foreground">No run yet. Results appear beside the score once one finishes.</p>
          )}
        </div>
        <div className="p-4">
          <StageProgress showElapsed={false} steps={runSteps("queued").map((s) => ({ ...s, state: "pending" }))} title="pipeline" />
        </div>
        <div className="flex flex-col gap-1.5 p-4">
          <span className="label-mono">what gets read</span>
          <p className="text-body-sm text-muted-foreground">
            Public repositories only: languages, READMEs and dependency manifests (package.json, requirements.txt).
          </p>
        </div>
      </aside>
    </div>
  );
}
