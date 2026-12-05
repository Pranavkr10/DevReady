import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setMockScenario } from "@/mocks/analysis";
import { resetMockHistory } from "@/mocks/history";
import { setJobsScenario } from "@/mocks/jobs";
import { api } from "@/services/api";
import { mockConfig } from "@/services/mock/analyses";
import { mockJobsConfig } from "@/services/mock/jobs";
import { renderApp } from "@/test/render";

beforeEach(() => {
  mockConfig.delayMs = 20;
  mockJobsConfig.delayMs = 10;
  setMockScenario("success");
  setJobsScenario("jobs");
  resetMockHistory();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const jobList = () => screen.findByRole("list", { name: "Jobs" });
const rowNames = () =>
  within(screen.getByRole("list", { name: "Jobs" }))
    .getAllByRole("button")
    .map((b) => b.textContent ?? "");

describe("Jobs index", () => {
  it("lists stored, unexpired postings with a pager", async () => {
    renderApp("/jobs");
    await jobList();
    expect(rowNames()).toHaveLength(11);
    expect(rowNames().some((n) => n.includes("Platform Engineer"))).toBe(false); // expired
    expect(screen.getByText("1–11 of 11")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    expect(screen.getByText(/no scores yet/)).toBeInTheDocument();
  });

  it("searches title, company and description after typing stops", async () => {
    const user = userEvent.setup();
    renderApp("/jobs");
    await jobList();
    await user.type(screen.getByLabelText("Search title, company or description"), "kafka");
    await waitFor(() => expect(rowNames()).toHaveLength(1));
    expect(rowNames()[0]).toMatch(/Fernweh Mobility · Backend Developer/);
  });

  it("filters to remote postings and can include expired ones", async () => {
    const user = userEvent.setup();
    renderApp("/jobs");
    await jobList();
    await user.click(screen.getByRole("button", { name: "remote" }));
    await waitFor(() => expect(rowNames()).toHaveLength(5));
    await user.click(screen.getByRole("button", { name: "expired" }));
    await waitFor(() => expect(rowNames()).toHaveLength(6));
    expect(rowNames().some((n) => n.includes("expired"))).toBe(true);
  });

  it("offers to clear filters when nothing matches", async () => {
    const user = userEvent.setup();
    renderApp("/jobs?q=cobol");
    expect(await screen.findByText("No stored jobs match these filters")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(rowNames()).toHaveLength(11));
    expect(screen.getByLabelText("Search title, company or description")).toHaveValue("");
  });
});

describe("Job details", () => {
  it("opens a drawer on narrow screens and returns focus on Escape", async () => {
    const user = userEvent.setup();
    renderApp("/jobs");
    await jobList();
    const row = screen.getByRole("button", { name: /Northwind Labs · Backend Engineer \(Python\)/ });
    await user.click(row);
    const dialog = await screen.findByRole("dialog", { name: "Northwind Labs · Backend Engineer (Python)" });
    expect(within(dialog).getByText("70k–85k", { exact: false })).toBeInTheDocument();
    expect(within(dialog).getByText("Kubernetes")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: /apply/i })).toHaveAttribute("target", "_blank");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(row).toHaveFocus();
  });

  it("shows a persistent reader with the first posting on wide screens", async () => {
    vi.spyOn(window, "matchMedia").mockImplementation(
      (q: string) =>
        ({ matches: true, media: q, addEventListener: () => {}, removeEventListener: () => {} }) as unknown as MediaQueryList,
    );
    const user = userEvent.setup();
    renderApp("/jobs");
    await jobList();
    const reader = screen.getByRole("complementary", { name: "Job details" });
    // Before any click, the reader shows the first posting in the list.
    expect(rowNames()[0]).toMatch(/^Fernweh Mobility · Backend Developer \(Go\/Python\)/);
    expect(within(reader).getByRole("heading", { name: "Backend Developer (Go/Python)" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Quill & Co/ }));
    expect(within(reader).getByRole("heading", { name: "Frontend Engineer (React)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Quill & Co/ })).toHaveAttribute("aria-current", "true");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("scores postings and marks skills once an analysis has run", async () => {
    const user = userEvent.setup();
    renderApp("/analyze");
    await user.type(screen.getByLabelText("GitHub username"), "octocat");
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    await screen.findByRole("region", { name: /results for @octocat/i });
    await user.click(screen.getAllByRole("link", { name: "Jobs" })[0]);
    await jobList();
    expect(screen.getByText(/scores from your latest analysis/)).toHaveTextContent("6 scored");
    const row = screen.getByRole("button", { name: /Northwind Labs · Backend Engineer \(Python\).*84 match/ });
    await user.click(row);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/84 match/i)).toBeInTheDocument();
    expect(within(dialog).getByText("Python").parentElement).toHaveTextContent("(you have this)");
    expect(within(dialog).getByText("Kubernetes").parentElement).toHaveTextContent("(missing)");
  });
});

describe("Jobs states", () => {
  it("explains an empty store", async () => {
    setJobsScenario("empty");
    renderApp("/jobs");
    expect(await screen.findByText("No jobs stored yet")).toBeInTheDocument();
  });

  it("shows an error with a working retry", async () => {
    const user = userEvent.setup();
    setJobsScenario("error");
    renderApp("/jobs");
    expect(await screen.findByText("Couldn't load jobs")).toBeInTheDocument();
    setJobsScenario("jobs");
    await user.click(screen.getByRole("button", { name: /try again/i }));
    await jobList();
  });

  it("calls the real GET /jobs with the filters when mocks are off", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    const get = vi.spyOn(api, "get").mockResolvedValue({ data: { items: [], total: 0, limit: 20, offset: 0 } });
    renderApp("/jobs?q=python&remote=1&loc=Berlin");
    expect(await screen.findByText("No stored jobs match these filters")).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("/jobs", {
      params: { limit: 20, keyword: "python", location: "Berlin", remote: true, include_expired: undefined, offset: 0 },
    });
    expect(screen.queryByLabelText("Mock scenario")).not.toBeInTheDocument();
  });
});
