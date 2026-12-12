import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setMockScenario } from "@/mocks/analysis";
import { resetMockHistory } from "@/mocks/history";
import { buildMockProfile, setProfileScenario } from "@/mocks/profile";
import { api } from "@/services/api";
import { mockConfig } from "@/services/mock/analyses";
import { mockProfileConfig } from "@/services/mock/profile";
import { renderApp } from "@/test/render";

beforeEach(() => {
  mockConfig.delayMs = 20;
  mockProfileConfig.delayMs = 10;
  setMockScenario("success");
  setProfileScenario("profile");
  resetMockHistory();
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const repos = () => screen.findByRole("list", { name: "Repositories" });
const repoNames = (list: HTMLElement) =>
  within(list).getAllByRole("button").map((b) => b.textContent?.match(/Details for (\S+)$/)?.[1]);

describe("Profile", () => {
  it("asks for a username when there's no analysis to start from", () => {
    renderApp("/profile");
    expect(screen.getByText("Choose a GitHub profile")).toBeInTheDocument();
  });

  it("validates the username before loading", async () => {
    const user = userEvent.setup();
    renderApp("/profile");
    await user.type(screen.getByLabelText("GitHub username"), "-bad-");
    await user.click(screen.getByRole("button", { name: "Load profile" }));
    expect(screen.getByText(/letters, numbers and single hyphens/)).toBeInTheDocument();
  });

  it("loads a profile: header, timeline, languages, and repos with skipped ones last", async () => {
    const user = userEvent.setup();
    renderApp("/profile");
    await user.type(screen.getByLabelText("GitHub username"), "octocat");
    await user.click(screen.getByRole("button", { name: "Load profile" }));
    const list = await repos();
    expect(screen.getByRole("heading", { name: /Mona Octocat @octocat/ })).toBeInTheDocument();
    expect(screen.getByText(/8 public repos · 5 analyzed/i)).toBeInTheDocument();
    expect(repoNames(list)).toEqual(["devready", "portfolio-site", "lpr-opencv", "scraper-kit", "dotfiles", "fastapi", "old-blog", "scratch"]);
    expect(screen.getByRole("img", { name: /devready: last push 2d ago, active, weight 1\.00/ })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Language distribution" })).toBeInTheDocument();
    expect(screen.getByText(/cached · fetched/)).toBeInTheDocument();
  });

  it("expands a repo to its detected skills, and explains skipped ones", async () => {
    const user = userEvent.setup();
    renderApp("/profile?user=octocat");
    await repos();
    await user.click(screen.getByRole("button", { name: /Details for devready/ }));
    expect(screen.getByText(/evidence weight 1\.00 · 4 open issues/)).toBeInTheDocument();
    expect(screen.getByText("FastAPI")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Details for fastapi/ }));
    expect(screen.getByText(/Forks aren't analyzed/)).toBeInTheDocument();
  });

  it("refresh bypasses the cache", async () => {
    const user = userEvent.setup();
    renderApp("/profile?user=octocat");
    await repos();
    await user.click(screen.getByRole("button", { name: "refresh" }));
    await waitFor(() => expect(screen.getByText(/fresh · fetched/)).toBeInTheDocument());
  });

  it("opens on the latest analysis's username", async () => {
    const user = userEvent.setup();
    renderApp("/analyze");
    await user.type(screen.getByLabelText("GitHub username"), "hubber");
    await user.click(screen.getByRole("button", { name: /run analysis/i }));
    await screen.findByRole("region", { name: /results for @hubber/i });
    await user.click(screen.getAllByRole("link", { name: "Profile" })[0]);
    await repos();
    expect(screen.getByLabelText("GitHub username")).toHaveValue("hubber");
    expect(screen.getByRole("link", { name: "@hubber" })).toHaveAttribute("href", "https://github.com/hubber");
  });
});

describe("Profile states", () => {
  it("warns about a stale, partial snapshot", async () => {
    setProfileScenario("stale");
    renderApp("/profile?user=octocat");
    await repos();
    expect(screen.getByText(/^partial snapshot:/)).toBeInTheDocument();
    expect(screen.getByText(/stale · fetched/)).toHaveClass("text-warn");
  });

  it("explains an account with no public repositories", async () => {
    setProfileScenario("no-repos");
    renderApp("/profile?user=newbie");
    expect(await screen.findByText("No public repositories")).toBeInTheDocument();
  });

  it("shows not-found and failures as errors with retry", async () => {
    const user = userEvent.setup();
    setProfileScenario("not-found");
    renderApp("/profile?user=nobody");
    expect(await screen.findByText(/GitHub has no user named "nobody"/)).toBeInTheDocument();
    setProfileScenario("profile");
    await user.click(screen.getByRole("button", { name: /try again/i }));
    await repos();
  });

  it("loads from the real profile endpoint", async () => {
    vi.stubEnv("VITE_USE_MOCKS", "false");
    const get = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: buildMockProfile("octocat", "profile", false) });
    renderApp("/profile?user=octocat");
    await repos();
    expect(get).toHaveBeenCalledWith("/profiles/octocat", expect.objectContaining({ timeout: 120_000 }));
    expect(screen.queryByLabelText("Mock scenario")).not.toBeInTheDocument();
  });
});
