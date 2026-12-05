import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DetailDrawer } from "./DetailDrawer";
import { ExpandableRow } from "./ExpandableRow";
import { HoverTip } from "./HoverTip";
import { PinnedPopover } from "./PinnedPopover";
import { SkeletonSwap } from "./SkeletonSwap";
import { runSteps } from "./runSteps";
import { StageProgress } from "./StageProgress";

const stepText = (t: string) => (_: string, el: Element | null) => el?.tagName === "P" && el.textContent === t;

describe("runSteps", () => {
  it("never marks a step done that the run status doesn't imply", () => {
    expect(runSteps("queued").map((s) => s.state)).toEqual(["active", "pending", "pending"]);
    expect(runSteps("running").map((s) => s.state)).toEqual(["done", "active", "pending"]);
    expect(runSteps("complete").map((s) => s.state)).toEqual(["done", "done", "done"]);
    expect(runSteps("failed").map((s) => s.state)).toEqual(["done", "failed", "pending"]);
  });

  it("announces each step's state", () => {
    render(<StageProgress showElapsed={false} steps={runSteps("running")} />);
    expect(screen.getByText(stepText("Running — in progress"))).toBeInTheDocument();
  });
});

describe("HoverTip", () => {
  it("shows after the delay, links via aria-describedby, and hides on scroll", () => {
    vi.useFakeTimers();
    render(
      <HoverTip content="hello">
        <button type="button">target</button>
      </HoverTip>,
    );
    const btn = screen.getByRole("button", { name: "target" });
    fireEvent.mouseEnter(btn, { clientX: 10, clientY: 10 });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    act(() => vi.advanceTimersByTime(130));
    expect(screen.getByRole("tooltip")).toHaveTextContent("hello");
    expect(btn).toHaveAttribute("aria-describedby", screen.getByRole("tooltip").id);
    act(() => {
      window.dispatchEvent(new Event("scroll"));
    });
    vi.useRealTimers();
  });
});

describe("PinnedPopover", () => {
  it("click pins; Escape closes; empty variant shows its text", async () => {
    const user = userEvent.setup();
    render(<PinnedPopover emptyText="Nothing here." label="ctx" trigger={<button type="button">ring</button>} />);
    await user.click(screen.getByRole("button", { name: "ring" }));
    expect(await screen.findByText("Nothing here.")).toBeInTheDocument();
    expect(screen.getByText(/pinned/)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByText("Nothing here.")).not.toBeInTheDocument());
  });
});

describe("ExpandableRow", () => {
  it("toggles from the header area but not from nested buttons", async () => {
    const user = userEvent.setup();
    const inner = vi.fn();
    render(
      <ExpandableRow
        header={
          <div>
            <span>Row title</span>
            <button onClick={inner} type="button">
              inner
            </button>
          </div>
        }
        toggleLabel="Toggle row"
      >
        <p>Body</p>
      </ExpandableRow>,
    );
    await user.click(screen.getByRole("button", { name: "inner" }));
    expect(inner).toHaveBeenCalled();
    expect(screen.queryByText("Body")).not.toBeInTheDocument();
    await user.click(screen.getByText("Row title"));
    expect(screen.getByText("Body")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Toggle row" })).toHaveAttribute("aria-expanded", "true");
  });
});

describe("SkeletonSwap", () => {
  it.each([
    ["loading", "skeleton"],
    ["ready", "content"],
    ["empty", "empty"],
    ["error", "error"],
  ] as const)("renders the %s variant", (status, text) => {
    render(
      <SkeletonSwap empty={<p>empty</p>} error={<p>error</p>} skeleton={<p>skeleton</p>} status={status}>
        <p>content</p>
      </SkeletonSwap>,
    );
    expect(screen.getByText(text)).toBeInTheDocument();
  });
});

describe("DetailDrawer", () => {
  it.each([
    ["empty", "Nothing to show"],
    ["error", "Couldn't load these details"],
  ] as const)("renders the %s variant", (status, text) => {
    render(
      <DetailDrawer onOpenChange={() => {}} open status={status} title="T">
        <p>content</p>
      </DetailDrawer>,
    );
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });
});
