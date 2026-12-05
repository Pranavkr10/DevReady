import type { ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTopbarSlot } from "./topbarSlot";

/** Renders page-specific controls in the shell's 52px topbar. */
export function TopbarActions({ children }: { children: ReactNode }) {
  const slot = useTopbarSlot();
  return slot ? createPortal(children, slot) : null;
}
