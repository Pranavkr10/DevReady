import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { AnalysisResults } from "@/components/analysis/AnalysisResults";
import { ResultsSkeleton } from "@/components/analysis/AnalysisStates";
import { RunStrip } from "@/components/analysis/RunStrip";
import { Workbench, type LastRun } from "@/components/analysis/Workbench";
import { Gutter } from "@/components/common/Gutter";
import { MockScenarioPicker } from "@/components/common/MockScenarioPicker";
import { runSteps, SkeletonSwap, StageProgress, StateBlock, type AsyncStatus } from "@/components/interaction";
import { TopbarActions } from "@/components/layout/TopbarActions";
import { useAnalysisRun } from "@/hooks/useAnalysisRun";
import { DEFAULT_FORM_VALUES, fromAnalysisRequest, relaxFilters, toAnalysisRequest } from "@/lib/analysisForm";
import { isMockMode } from "@/lib/env";
import { spring } from "@/lib/motion";
import { getMockScenario, MOCK_SCENARIOS, setMockScenario } from "@/mocks/analysis";
import type { AnalysisFormValues } from "@/types/analysis";
import type { PrefillState, RerunState } from "@/types/history";

/** Neutral status copy for a run the API reports only as "in flight". */
const RUNNING_COPY = [
  "waiting for the analysis service…",
  "reading public repositories and scoring jobs",
  "larger profiles take a little longer",
];

const collapse = {
  initial: { height: 0, opacity: 0 },
  animate: { height: "auto", opacity: 1 },
  exit: { height: 0, opacity: 0 },
  transition: spring.settle,
} as const;

function StatusTag({ status }: { status: "running" | "failed" | "complete" | null }) {
  if (status === "running") return <span className="text-signal">RUNNING</span>;
  if (status === "failed") return <span className="text-danger">FAILED</span>;
  return null;
}

export default function AnalyzePage() {
  const run = useAnalysisRun();
  const location = useLocation();
  // A re-run from History, or a username from Welcome, arrives as router
  // state and pre-fills the form once.
  const [values, setValues] = useState<AnalysisFormValues>(() => {
    const state = location.state as (Partial<RerunState> & Partial<PrefillState>) | null;
    if (state?.rerun) return fromAnalysisRequest(state.rerun.request, new Date(state.rerun.madeAt));
    if (state?.prefill) return { ...DEFAULT_FORM_VALUES, username: state.prefill.username };
    return DEFAULT_FORM_VALUES;
  });
  const [editing, setEditing] = useState(true);
  const resultsRef = useRef<HTMLDivElement>(null);
  const showForm = editing || !run.request;

  const submit = (v: AnalysisFormValues) => {
    setValues(v);
    setEditing(false);
    run.run(toAnalysisRequest(v));
  };

  // Small screens: keep the run in view as the form collapses.
  useEffect(() => {
    if (run.state === "loading" && window.matchMedia?.("(max-width: 1023px)").matches) {
      resultsRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    }
  }, [run.state]);

  const relaxed = run.request ? relaxFilters(run.request.filters) : null;
  const relax =
    relaxed && run.request
      ? { label: relaxed.label, apply: () => run.run({ ...run.request!, filters: relaxed.filters }) }
      : null;

  const lastRun: LastRun | null =
    run.result && run.request
      ? {
          username: run.request.username,
          role: run.request.target_role,
          score: run.result.readiness.status === "scored" ? run.result.readiness.score : null,
        }
      : null;

  const swapStatus: AsyncStatus =
    run.state === "loading" ? "loading" : run.state === "error" ? "error" : run.result ? "ready" : "empty";
  const showProgress = run.runStatus === "running" || run.runStatus === "failed";

  return (
    <>
      {isMockMode() && (
        <TopbarActions>
          <MockScenarioPicker
            get={getMockScenario}
            hint="The Analyze page uses mock data until the backend has an analysis endpoint. Pick a scenario, then run an analysis."
            scenarios={MOCK_SCENARIOS}
            set={setMockScenario}
          />
        </TopbarActions>
      )}
      <h1 className="sr-only">Analyze: market fit from GitHub evidence</h1>

      {/* One bordered surface: the workbench collapses into a run strip + results. */}
      <div className="rounded-lg border border-hairline bg-surface">
        <AnimatePresence initial={false}>
          {showForm ? (
            <motion.section aria-label="Analysis input" className="overflow-hidden" key="form" {...collapse}>
              <Workbench
                isSubmitting={run.state === "loading"}
                lastRun={lastRun}
                onCancel={run.request ? () => setEditing(false) : undefined}
                onSubmit={submit}
                values={values}
              />
            </motion.section>
          ) : (
            <motion.div key="run" {...collapse} className="overflow-clip">
              <RunStrip
                disabled={run.state === "loading"}
                onEdit={() => setEditing(true)}
                request={run.request!}
                status={<StatusTag status={run.runStatus} />}
              />
              <AnimatePresence initial={false}>
                {showProgress && (
                  <motion.div className="overflow-hidden" key="progress" {...collapse}>
                    <div className="flex flex-col border-b border-hairline lg:flex-row">
                      <Gutter>
                        <span className={run.runStatus === "failed" ? "text-danger" : "text-signal"}>
                          run
                          <br className="hidden lg:block" /> {run.runStatus === "failed" ? "stop" : "live"}
                        </span>
                      </Gutter>
                      <div className="min-w-0 flex-1 p-4 sm:px-6">
                        <StageProgress messages={RUNNING_COPY} steps={runSteps(run.runStatus!)} title="pipeline" />
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

              <div className="scroll-mt-16" ref={resultsRef}>
                <SkeletonSwap
                  empty={null}
                  error={
                    <div className="p-4">
                      <StateBlock kind="error" onRetry={run.retry} title="The analysis didn't finish">
                        {run.error}
                      </StateBlock>
                    </div>
                  }
                  skeleton={<ResultsSkeleton />}
                  status={swapStatus}
                >
                  {run.result && <AnalysisResults relax={relax} result={run.result} />}
                </SkeletonSwap>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </>
  );
}
