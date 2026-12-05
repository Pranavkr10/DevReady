/**
 * DEV ONLY — isolated gallery of the interaction primitives in every
 * variant (populated, loading, empty, error). Not routed in production.
 */
import { useState, type ReactNode } from "react";
import {
  DetailDrawer,
  ExpandableRow,
  ExpandableRowSkeleton,
  HoverTip,
  PinnedPopover,
  ResultReveal,
  RevealSection,
  runSteps,
  SkeletonSwap,
  StageProgress,
  StateBlock,
  type AsyncStatus,
  type RunStatus,
} from "@/components/interaction";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

function Specimen({ name, layer, children }: { name: string; layer: string; children: ReactNode }) {
  return (
    <section className="surface">
      <header className="flex items-baseline justify-between border-b border-hairline px-4 py-2.5">
        <h2 className="font-mono text-[13px]">{`<${name}>`}</h2>
        <span className="label-mono">{layer}</span>
      </header>
      <div className="space-y-4 p-4">{children}</div>
    </section>
  );
}

const STATUSES: AsyncStatus[] = ["loading", "ready", "empty", "error"];
const RUNS: RunStatus[] = ["queued", "running", "complete", "failed"];

export default function PrimitivesPage() {
  const [drawer, setDrawer] = useState<AsyncStatus | null>(null);
  const [swap, setSwap] = useState<AsyncStatus>("loading");
  const [replay, setReplay] = useState(0);

  return (
    <>
      <PageHeader
        description="Every primitive in every variant. Pages compose these and never invent their own."
        eyebrow="dev"
        title="Interaction primitives"
      />
      <div className="grid gap-3 lg:grid-cols-2">
        <Specimen layer="tooltip" name="HoverTip">
          <div className="flex flex-wrap gap-2">
            <HoverTip content="Follows the cursor; dismisses on scroll or Esc.">
              <Button variant="outline">Default</Button>
            </HoverTip>
            <HoverTip content="No repository evidence found" tone="warn">
              <Button variant="outline">Warn (empty data)</Button>
            </HoverTip>
          </div>
        </Specimen>

        <Specimen layer="tooltip → pinned" name="PinnedPopover">
          <div className="flex flex-wrap gap-2">
            <PinnedPopover label="populated" trigger={<Button variant="outline">Hover, then click</Button>}>
              <p className="text-muted-foreground">Hover previews, click commits. Esc or outside click closes.</p>
            </PinnedPopover>
            <PinnedPopover emptyText="No context to show for this value." label="empty" trigger={<Button variant="outline">Empty</Button>} />
          </div>
        </Specimen>

        <Specimen layer="accordion" name="ExpandableRow">
          <div className="space-y-1">
            <ExpandableRow header={<p className="px-3 py-2.5 text-[13px]">Default row — click anywhere</p>} toggleLabel="Toggle default row">
              <p className="px-3 pb-3 text-[13px] text-muted-foreground">Height measured by AnimatePresence.</p>
            </ExpandableRow>
            <ExpandableRow header={<p className="px-3 py-2.5 text-[13px]">Warn tone (failed run)</p>} tone="warn" toggleLabel="Toggle warn row">
              <StateBlock className="mx-3 mb-3" kind="error" title="Run failed">GitHub rate limit reached.</StateBlock>
            </ExpandableRow>
            <ExpandableRowSkeleton />
          </div>
        </Specimen>

        <Specimen layer="drawer" name="DetailDrawer">
          <div className="flex flex-wrap gap-2">
            {STATUSES.map((s) => (
              <Button key={s} onClick={() => setDrawer(s)} size="sm" variant="outline">
                {s}
              </Button>
            ))}
          </div>
          <DetailDrawer
            description="mono metadata line"
            emptyText="Nothing was returned for this item."
            errorText="The request failed."
            onOpenChange={(o) => !o && setDrawer(null)}
            onRetry={() => setDrawer("loading")}
            open={drawer !== null}
            status={drawer ?? "ready"}
            title={`Drawer · ${drawer ?? ""}`}
          >
            <p className="text-[13px] text-muted-foreground">Populated content.</p>
          </DetailDrawer>
        </Specimen>

        <Specimen layer="staged" name="StageProgress">
          <div className="grid gap-5 sm:grid-cols-2">
            {RUNS.map((r) => (
              <div key={r}>
                <p className="label-mono mb-2">{r}</p>
                <StageProgress messages={r === "running" ? ["Rotating status copy…", "…never fake sub-steps."] : undefined} showElapsed={false} steps={runSteps(r)} />
              </div>
            ))}
          </div>
        </Specimen>

        <Specimen layer="async surface" name="SkeletonSwap">
          <div className="flex flex-wrap gap-2">
            {STATUSES.map((s) => (
              <Button key={s} onClick={() => setSwap(s)} size="sm" variant={swap === s ? "default" : "outline"}>
                {s}
              </Button>
            ))}
          </div>
          <SkeletonSwap
            empty={<StateBlock kind="empty" title="Empty">With a next action.</StateBlock>}
            error={<StateBlock kind="error" onRetry={() => setSwap("loading")} title="Error" />}
            skeleton={
              <div className="space-y-2 rounded-lg border border-hairline p-4">
                <Skeleton className="h-3 w-1/3" />
                <Skeleton className="h-3 w-2/3" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            }
            status={swap}
          >
            <div className="space-y-1 rounded-lg border border-hairline p-4 text-[13px]">
              <p>Content line one</p>
              <p className="text-muted-foreground">Content line two</p>
              <p className="text-muted-foreground">Content line three</p>
            </div>
          </SkeletonSwap>
        </Specimen>

        <Specimen layer="results" name="ResultReveal">
          <Button onClick={() => setReplay((n) => n + 1)} size="sm" variant="outline">
            Replay
          </Button>
          <ResultReveal key={replay}>
            <div className="space-y-1.5">
              <RevealSection phase="score">
                <div className="rounded border border-hairline px-3 py-2 font-mono text-xs">score · t=0</div>
              </RevealSection>
              {[0, 1, 2].map((i) => (
                <RevealSection index={i} key={`s${i}`} phase="skills">
                  <div className="rounded border border-hairline px-3 py-2 font-mono text-xs">skill {i} · 60ms stagger</div>
                </RevealSection>
              ))}
              {[0, 1, 2].map((i) => (
                <RevealSection index={i} key={`j${i}`} phase="jobs">
                  <div className="rounded border border-hairline px-3 py-2 font-mono text-xs">job {i} · 40ms stagger</div>
                </RevealSection>
              ))}
            </div>
          </ResultReveal>
        </Specimen>
      </div>
    </>
  );
}
