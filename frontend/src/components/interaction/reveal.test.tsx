import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const reduced = vi.hoisted(() => ({ value: false }));
vi.mock("framer-motion", async (importOriginal) => ({
  ...(await importOriginal<typeof import("framer-motion")>()),
  useReducedMotion: () => reduced.value,
}));

import { REVEAL, useReveal } from "./reveal";
import { ResultReveal } from "./ResultReveal";

function Probe() {
  const { reduced: r, delay } = useReveal();
  return (
    <p>
      {String(r)} {delay("skills", 10)} {delay("jobs", 5)}
    </p>
  );
}

/** Settle time for the soft spring (k=120, c=20, m=1) to within ~1%: 4 / (ζω). */
const SOFT_SETTLE = 4 / (20 / 2);

describe("ResultReveal timeline", () => {
  it("fits the 1.8s budget for a typical result (11 skills, 6 jobs)", () => {
    const ring = REVEAL.score + REVEAL.ringDuration;
    const skills = REVEAL.skills + 10 * REVEAL.stagger.skills + SOFT_SETTLE;
    const jobs = REVEAL.jobs + 5 * REVEAL.stagger.jobs + SOFT_SETTLE;
    expect(Math.max(ring, skills, jobs)).toBeLessThan(1.8);
  });

  it("removes every delay under reduced motion", () => {
    reduced.value = true;
    render(
      <ResultReveal>
        <Probe />
      </ResultReveal>,
    );
    expect(screen.getByText("true 0 0")).toBeInTheDocument();
    reduced.value = false;
  });

  it("staggers skills by 60ms and jobs by 40ms otherwise", () => {
    render(
      <ResultReveal>
        <Probe />
      </ResultReveal>,
    );
    expect(screen.getByText(`false ${0.35 + 10 * 0.06} ${0.7 + 5 * 0.04}`)).toBeInTheDocument();
  });
});
