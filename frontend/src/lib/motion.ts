import type { Transition } from "framer-motion";

/**
 * The only three springs in the app. Interactive elements never use linear
 * easing; pick the preset by what is moving, not by taste.
 */
export const spring = {
  /** Tooltips, chips, hover lifts, press states. */
  snap: { type: "spring", stiffness: 400, damping: 30 },
  /** Panels, drawers, accordions. */
  settle: { type: "spring", stiffness: 260, damping: 26 },
  /** Page-level and chart entrances. */
  soft: { type: "spring", stiffness: 120, damping: 20 },
} as const satisfies Record<string, Transition>;

/** Non-interactive fades (crossfades, page outlet). */
export const fade = {
  outlet: { duration: 0.08, ease: "easeOut" },
  swap: { duration: 0.18, ease: "easeOut" },
} as const satisfies Record<string, Transition>;

/** Hover lift for interactive cards: 1px up; borders brighten via CSS. */
export const hoverLift = { y: -1 } as const;
export const pressDown = { scale: 0.98 } as const;
