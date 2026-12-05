import { motion, useReducedMotion } from "framer-motion";
import type { ReactNode } from "react";
import { spring } from "@/lib/motion";
import { RevealContext, useReveal, type RevealPhase } from "./reveal";

/** Wraps a results screen; reduced motion removes stagger and draw. */
export function ResultReveal({ children }: { children: ReactNode }) {
  const reduced = useReducedMotion() ?? false;
  return <RevealContext.Provider value={{ reduced }}>{children}</RevealContext.Provider>;
}

/** A result section: fades up once when it scrolls into view. */
export function RevealSection({
  phase,
  index = 0,
  children,
  className,
  as = "div",
}: {
  phase: RevealPhase;
  index?: number;
  children: ReactNode;
  className?: string;
  as?: "div" | "li" | "section";
}) {
  const { reduced, delay } = useReveal();
  const Comp = motion[as];
  return (
    <Comp
      className={className}
      initial={reduced ? false : { opacity: 0, y: 6 }}
      transition={{ ...spring.soft, delay: delay(phase, index) }}
      viewport={{ once: true, amount: 0.3 }}
      whileInView={{ opacity: 1, y: 0 }}
    >
      {children}
    </Comp>
  );
}
