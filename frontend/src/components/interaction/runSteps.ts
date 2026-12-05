export type StepState = "done" | "active" | "pending" | "failed";

export interface ProgressStep {
  id: string;
  label: string;
  detail?: string;
  state: StepState;
}

/** The only run states DevReady can report. */
export type RunStatus = "queued" | "running" | "complete" | "failed";

/**
 * Maps a backend-reported run status to steps. Nothing is marked done that
 * the status doesn't imply: "running" means it was submitted, nothing more.
 */
export function runSteps(status: RunStatus): ProgressStep[] {
  const submitted: StepState = status === "queued" ? "active" : "done";
  const running: StepState =
    status === "running" ? "active" : status === "complete" ? "done" : status === "failed" ? "failed" : "pending";
  const complete: StepState = status === "complete" ? "done" : "pending";
  return [
    { id: "submitted", label: "Submitted", state: submitted },
    { id: "running", label: status === "failed" ? "Failed" : "Running", state: running },
    { id: "complete", label: "Complete", state: complete },
  ];
}
