import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setMockScenario } from "@/mocks/analysis";
import { resetMockHistory, setHistoryScenario } from "@/mocks/history";
import { mockConfig } from "@/services/mock/analyses";
import { mockHistoryConfig } from "@/services/mock/history";
import { renderApp } from "@/test/render";

beforeEach(() => {
  mockConfig.delayMs = 20;
  mockHistoryConfig.delayMs = 20;
  setMockScenario("success");
  resetMockHistory();
});
afterEach(() => vi.unstubAllEnvs());

const ledger = () => screen.findByRole("region", { name: "Analysis runs" });
const rowToggle = (id: string) => screen.getByRole("button", { name: new RegExp(`Details for run[.]${id}`) });

describe("History ledger", () => {
  it("lists saved runs newest first, with the failed run's error already open", async () => {
    renderApp("/history");
    const list = await ledger();
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(5));
    const rows = within(list).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent(/run\.7f2a.*backend engineer.*68\+4.*complete/);
    expect(rows[4]).toHaveTextContent(/no score/);
    expect(rowToggle("5d0b")).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/error: GitHub rate limit reached/)).toBeInTheDocument();
    expect(screen.getByText("5 runs · ledger")).toBeInTheDocument();
  });

  it("expands a run to show its stats and an honest comparison", async () => {
    const user = userEvent.setup();
    renderApp("/history");
    await ledger();
    await user.click(await screen.findByRole("button", { name: /Details for run\.7f2a/ }));
    expect(screen.getByText(/412 jobs evaluated · 0 excluded · 6 matches/)).toBeInTheDocument();
    expect(screen.getByText(/vs run\.6e1c/)).toBeInTheDocument();
    // The older run had Remote only on: a different job set, so it's flagged.
    expect(screen.getByText(/different filters/)).toBeInTheDocument();
  });

  it("re-runs a saved run by pre-filling Analyze", async () => {
    const user = userEvent.setup();
    renderApp("/history");
    await ledger();
    await user.click(await screen.findByRole("button", { name: /Details for run\.6e1c/ }));
    const detail = screen.getByText(/188 excluded/).closest("div")!;
    await user.click(within(detail).getByRole("button", { name: /re-run in analyze/i }));
    expect(await screen.findByLabelText("GitHub username")).toHaveValue("octocat");
    expect(screen.getByLabelText("Target role")).toHaveValue("backend");
    expect(screen.getByLabelText("Remote only")).toBeChecked();
    expect(screen.getByLabelText("Posted within 30 days")).toBeChecked();
  });

  it("adds a run made on Analyze to the top of the ledger", async () => {
    const user = userEvent.setup();
    renderApp("/analyze");
    await user.type(screen.getByLabelText("GitHub username"), "hubber");
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    await screen.findByRole("region", { name: /results for @hubber/i });
    await user.click(screen.getAllByRole("link", { name: "History" })[0]);
    const list = await ledger();
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(6));
    expect(within(list).getAllByRole("listitem")[0]).toHaveTextContent(/@hubber.*68.*complete/);
  });
});

describe("History states", () => {
  it("shows an empty state that leads to Analyze", async () => {
    const user = userEvent.setup();
    setHistoryScenario("empty");
    renderApp("/history");
    expect(await screen.findByText("No saved runs yet")).toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: /run an analysis/i }));
    expect(await screen.findByLabelText("GitHub username")).toBeInTheDocument();
  });

  it("shows an error with a working retry", async () => {
    const user = userEvent.setup();
    setHistoryScenario("error");
    renderApp("/history");
    expect(await screen.findByText("Couldn't load your runs")).toBeInTheDocument();
    setHistoryScenario("runs");
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByRole("button", { name: /Details for run\.7f2a/ })).toBeInTheDocument();
  });

  it("says so honestly against the real API", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    renderApp("/history");
    expect(await screen.findByText(/doesn't store analysis runs yet/i)).toBeInTheDocument();
    expect(screen.queryByLabelText("Mock scenario")).not.toBeInTheDocument();
  });
});
