import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { MotionGlobalConfig } from "framer-motion";
import { afterEach, vi } from "vitest";

// Motion is verified in the browser; tests check states and semantics.
MotionGlobalConfig.skipAnimations = true;

afterEach(() => cleanup());

// jsdom gaps used by Radix and Framer Motion.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;

/** Reports every element as visible at once so whileInView sections render. */
class IntersectionObserverStub {
  constructor(private cb: IntersectionObserverCallback) {}
  observe(target: Element) {
    this.cb(
      [{ isIntersecting: true, target, intersectionRatio: 1 } as IntersectionObserverEntry],
      this as unknown as IntersectionObserver,
    );
  }
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
}
globalThis.IntersectionObserver ??= IntersectionObserverStub as unknown as typeof IntersectionObserver;

window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: () => {},
  removeListener: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  dispatchEvent: () => false,
})) as typeof window.matchMedia;

/**
 * Pages are lazy-loaded in the app. In tests each loader returns a thenable
 * that resolves synchronously, so React.lazy renders the page on the first
 * pass and tests can query it right after render.
 */
vi.mock("@/pages/loaders", async () => {
  const [welcome, analyze, history, jobs, profile] = await Promise.all([
    import("@/pages/Welcome"),
    import("@/pages/Analyze"),
    import("@/pages/History"),
    import("@/pages/Jobs"),
    import("@/pages/Profile"),
  ]);
  const now = <M,>(mod: M) => () => ({ then: (resolve: (m: M) => void) => resolve(mod) }) as unknown as Promise<M>;
  return {
    pageLoaders: {
      "/": now(welcome),
      "/analyze": now(analyze),
      "/history": now(history),
      "/jobs": now(jobs),
      "/profile": now(profile),
    },
    prefetchPage: () => {},
  };
});

// jsdom has no 2D canvas; the Welcome background skips drawing without one.
HTMLCanvasElement.prototype.getContext = (() => null) as unknown as typeof HTMLCanvasElement.prototype.getContext;
