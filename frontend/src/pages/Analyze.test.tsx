import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { buildMockResult, setMockScenario, type MockScenario } from "@/mocks/analysis";
import { api } from "@/services/api";
import { mockConfig } from "@/services/mock/analyses";
import { renderApp } from "@/test/render";

beforeEach(() => {
  mockConfig.delayMs = 40;
  setMockScenario("success");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

/** Stepper rows read "<label> — <state>" across two nodes. */
const step = (t: string) => (_: string, el: Element | null) => el?.tagName === "P" && el.textContent === t;

async function analyze(user: ReturnType<typeof userEvent.setup>, scenario: MockScenario = "success") {
  setMockScenario(scenario);
  await user.type(screen.getByLabelText("GitHub username"), "octocat");
  await user.click(screen.getByRole("button", { name: /run analysis/i }));
}

describe("app shell", () => {
  it("switches between the four tabs", async () => {
    const user = userEvent.setup();
    renderApp("/analyze");
    expect(await screen.findByRole("heading", { level: 1, name: /market fit/i })).toBeInTheDocument();
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0];
    for (const [tab, heading] of [
      ["History", "History"],
      ["Jobs", "Jobs"],
      ["Profile", "Profile"],
    ]) {
      await user.click(within(nav).getByRole("link", { name: tab }));
      expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
    }
  });
});

describe("Analyze form", () => {
  it("shows validation errors instead of submitting", async () => {
    const user = userEvent.setup();
    renderApp();
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    expect(screen.getByText("Enter a GitHub username.")).toBeInTheDocument();
    expect(screen.getByText(/no run yet/i)).toBeInTheDocument();
  });

  it("asks for a custom role when Other is picked", async () => {
    const user = userEvent.setup();
    renderApp();
    await user.selectOptions(screen.getByLabelText("Target role"), "other");
    expect(screen.getByLabelText("Describe the role")).toBeInTheDocument();
  });

  it("shows every filter at once, with no hidden panel", () => {
    renderApp();
    for (const label of ["Location", "Employment", "Min salary", "Remote only", "Posted within 14 days"])
      expect(screen.getByLabelText(label)).toBeVisible();
  });

  it("toggles the include issues checkbox", async () => {
    const user = userEvent.setup();
    renderApp();
    const box = screen.getByRole("checkbox", { name: /include open issues & prs/i });
    expect(box).toBeChecked();
    await user.click(box);
    expect(box).not.toBeChecked();
  });
});

describe("Analyze run", () => {
  it("collapses the form into a summary with honest progress, then shows results", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    // Form is gone; the run summary and stepper take its place.
    expect(screen.queryByLabelText("GitHub username")).not.toBeInTheDocument();
    expect(screen.getByText("● @octocat")).toBeInTheDocument();
    expect(screen.getByText(step("Submitted — done"))).toBeInTheDocument();
    expect(screen.getByText(step("Running — in progress"))).toBeInTheDocument();
    expect(screen.getByText(step("Complete — not started"))).toBeInTheDocument();

    expect(await screen.findByRole("region", { name: /results for @octocat/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^market fit 68 out of 100/i })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Demonstrated skills" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Top skill gaps" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Backend Engineer \(Python\)/ })).toBeInTheDocument();
    // Progress disappears once the run is complete.
    await waitFor(() => expect(screen.queryByText(step("Running — in progress"))).not.toBeInTheDocument());
  });

  it("Edit restores the form with the previous values", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    await user.click(screen.getByRole("button", { name: /edit params/i }));
    expect(screen.getByLabelText("GitHub username")).toHaveValue("octocat");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByLabelText("GitHub username")).not.toBeInTheDocument());
  });

  it("expands a job row to show its score breakdown", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    const toggle = screen.getByRole("button", { name: "Score breakdown for Backend Engineer (Python)" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("table", { name: /score components for backend engineer/i })).toBeInTheDocument();
  });

  it("opens a job's detail drawer and closes it with Escape", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    const details = screen.getByRole("button", { name: "Details for Backend Engineer (Python)" });
    await user.click(details);
    const dialog = await screen.findByRole("dialog", { name: "Backend Engineer (Python)" });
    expect(within(dialog).getByText("Evidence for matched skills")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: /open posting/i })).toHaveAttribute("target", "_blank");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(details).toHaveFocus();
  });

  it("opens skill evidence, and an empty drawer for skills without evidence", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    await user.click(screen.getByRole("button", { name: /^Docker: evidence strength/ }));
    const dialog = await screen.findByRole("dialog", { name: "Docker" });
    expect(within(dialog).getByText("devready/README.md")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /^Git: no repository evidence found/ }));
    expect(await screen.findByText("No repository evidence returned")).toBeInTheDocument();
  });

  it("pins the market-fit context popover by keyboard", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    const ring = screen.getByRole("button", { name: /market fit 68 out of 100/i });
    ring.focus();
    await user.keyboard("{Enter}");
    expect(ring).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText(/pinned · esc to close/)).toBeInTheDocument();
    expect(screen.getByText(/best match score among the stored jobs/i)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(ring).toHaveAttribute("aria-expanded", "false"));
  });
});

describe("Analyze states", () => {
  it("replaces the score with the reason and threshold when evidence is insufficient", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user, "insufficient");
    expect(await screen.findByText(/insufficient repository evidence/i)).toBeInTheDocument();
    expect(screen.getByText(/no dependency manifest/)).toBeInTheDocument();
    expect(screen.getByText(/at least one repository with a readme/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^market fit/i })).not.toBeInTheDocument();
  });

  it("shows an error with a working retry", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user, "error");
    expect(await screen.findByText(/didn't finish/i)).toBeInTheDocument();
    expect(screen.getByText(step("Failed — failed"))).toBeInTheDocument();
    setMockScenario("success");
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByRole("region", { name: /results for @octocat/i })).toBeInTheDocument();
  });

  it("offers the closest relaxed filter when nothing matches", async () => {
    const user = userEvent.setup();
    renderApp();
    setMockScenario("no-matches");
    await user.type(screen.getByLabelText("GitHub username"), "octocat");
    await user.type(screen.getByLabelText("Min salary"), "90000");
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    expect(await screen.findByText("No jobs match these filters")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /remove the salary minimum and re-run/i }));
    expect(await screen.findByRole("heading", { name: /^Backend Engineer \(Python\)/ })).toBeInTheDocument();
  });
});

describe("mock → real swap", () => {
  it("switches to the real service with no component changes", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    const user = userEvent.setup();
    renderApp();
    expect(screen.queryByLabelText("Mock scenario")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("GitHub username"), "octocat");
    const post = vi
      .spyOn(api, "post")
      .mockImplementation(async (_url, request) => ({ data: buildMockResult("success", request as never) }));
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    expect(await screen.findByRole("region", { name: /results for @octocat/i })).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(1);
    const [url, body, config] = post.mock.calls[0];
    expect(url).toBe("/analyses/github");
    expect(body).toMatchObject({ username: "octocat", include_issues_and_prs: true });
    expect(config).toMatchObject({ timeout: 120_000 });
  });

  it("shows the API's error message when the real service fails", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    const user = userEvent.setup();
    renderApp();
    vi.spyOn(api, "post").mockRejectedValue(new Error("That isn't a valid GitHub username."));
    await user.type(screen.getByLabelText("GitHub username"), "octocat");
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    expect(await screen.findByText("That isn't a valid GitHub username.")).toBeInTheDocument();
  });
});

describe("evidence trace", () => {
  it("dims jobs that don't list a hovered skill, and gaps a hovered job doesn't list", async () => {
    const user = userEvent.setup();
    renderApp();
    await analyze(user);
    await screen.findByRole("region", { name: /results for @octocat/i });
    const jobs = within(screen.getByRole("region", { name: "Job matches" })).getAllByRole("listitem");
    const dimmed = () => jobs.filter((li) => li.innerHTML.includes("opacity-[0.32]")).length;

    await user.hover(screen.getByRole("button", { name: /^Docker: evidence strength/ }));
    expect(dimmed()).toBeGreaterThan(0);
    expect(dimmed()).toBeLessThan(jobs.length);
    expect(screen.getByText("jobs listing Docker")).toBeInTheDocument();
    await user.unhover(screen.getByRole("button", { name: /^Docker: evidence strength/ }));
    expect(dimmed()).toBe(0);

    await user.hover(screen.getByText("Northwind Labs"));
    expect(screen.getByText(/^tracing: /)).toBeInTheDocument();
    const gapRows = within(screen.getByRole("region", { name: "Top skill gaps" })).getAllByLabelText(/matched jobs$/);
    expect(gapRows.some((r) => r.className.includes("opacity-[0.32]"))).toBe(true);
  });
});
