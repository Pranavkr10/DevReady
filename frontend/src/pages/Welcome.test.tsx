import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/render";

describe("Welcome", () => {
  it("is the landing page and links into the app", async () => {
    renderApp("/");
    expect(screen.getByRole("heading", { level: 1, name: /match jobs to your github/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /open the app/i })).toHaveAttribute("href", "/analyze");
  });

  it("lists the taxonomy's categories on request", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await user.click(screen.getByRole("button", { name: /105 skills/i }));
    expect(screen.getByText("programming languages")).toBeInTheDocument();
    expect(screen.getByText("version control")).toBeInTheDocument();
  });

  it("rejects an invalid handle", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await user.type(screen.getByLabelText("GitHub username"), "not a handle");
    await user.click(screen.getByRole("button", { name: /continue/i }));
    expect(screen.getByLabelText("GitHub username")).toHaveAttribute("aria-invalid", "true");
  });

  it("opens Analyze with the chosen username filled in", async () => {
    const user = userEvent.setup();
    renderApp("/");
    await user.click(screen.getByRole("button", { name: /gaearon/i }));
    await user.click(screen.getByRole("button", { name: /continue/i }));
    expect(await screen.findByRole("heading", { level: 1, name: /market fit/i })).toBeInTheDocument();
    expect(screen.getByLabelText("GitHub username")).toHaveValue("gaearon");
  });
});
